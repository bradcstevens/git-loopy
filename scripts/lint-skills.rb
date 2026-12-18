#!/usr/bin/env ruby
# frozen_string_literal: true

begin
  require "cgi"
  require "json"
  require "open3"
  require "optparse"
  require "psych"
  require "set"
  require "uri"
rescue LoadError => error
  warn "error [tool/dependency]: #{error.message}"
  exit 2
end

module SkillMarkdown
  LABEL = /\[(?:\\.|[^\[\]\\\n]|\[(?:\\.|[^\[\]\\\n])*\])*\]/
  DESTINATION = /(?:
    <(?<angled>(?:\\.|[^<>\\\n])*)> |
    (?<bare>(?:\\.|[^\s<>\\()]|(?<group>\((?:\\.|[^\s<>\\()]|\g<group>)*\)))*)
  )/x
  TITLE = /(?:(?:[ \t]+|[ \t]*\n[ \t]*)(?:"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|\([^)\n]*\)))?/
  INLINE_LINK = /(?<!\\)#{LABEL}\([ \t\n]*#{DESTINATION}#{TITLE}[ \t\n]*\)/
  LINK_DEFINITION = /^ {0,3}(?!\[\^)#{LABEL}:[ \t]*(?:\n[ \t]*)?#{DESTINATION}#{TITLE}[ \t]*$/
  CODE_SPAN = /(?<![\\`])(`+)(?!`)(?:[^\n]|\n(?![ \t]*\n))*?(?<!`)\1(?!`)/

  def self.mask_code_spans(text)
    text.gsub(CODE_SPAN) { |span| span.gsub(/[^\n]/, " ") }
  end

  def self.mask_inline(lines, index, offset, original)
    content = lines[index][offset..-1]
    # A masked code continuation still belongs to its paragraph.
    has_code = content != original
    continuation = lines.drop(index + 1).take_while do |line|
      !line.strip.empty? &&
        !line.match?(/\A[ \t>]*(?:(?:[-+*]|\d{1,9}[.)])[ \t]+)?(?:`{3,}|~{3,})/)
    end
    comment = false
    # Match comments and code in source order; a marker inside code is literal.
    masked = (content + continuation.join).gsub(/<!--.*?(?:-->|\z)|#{CODE_SPAN}/m) do |span|
      next span if Regexp.last_match.begin(0) >= content.length

      if span.start_with?("<!--")
        comment = true unless span.lines.first.include?("-->")
      else
        has_code = true
      end
      span.gsub(/[^\n]/, " ")
    end
    current, *following = masked.lines
    following.each_with_index { |line, number| lines[index + number + 1] = line }
    [current || "", comment, has_code]
  end

  def self.visible_lines(body)
    fence = nil
    quoted_fence = false
    comment = false
    indented = false
    blank = true
    list_indent = 0
    lines = body.gsub("\r\n", "\n").lines
    inline_lines = lines.dup

    # Preserve the newlines in skipped blocks for source diagnostics.
    lines.each_with_index.map do |line, index|
      content = line.sub(/\A(?: {0,3}>[ \t]?)+/, "")
      quoted = content != line
      fence = nil if fence && quoted_fence && !quoted
      if fence
        closing = content.strip
        fence = nil if closing.size >= fence.size && closing.delete(fence[0]).empty?
        blank = true
        next "\n"
      end

      if comment
        _, ending, after = content.partition("-->")
        next "\n" if ending.empty?

        comment = false
        content = after
      end

      if (item = content.match(/\A {0,3}(?:[-+*]|\d{1,9}[.)])[ \t]+/))
        list_indent = item[0].length
        content = item.post_match
      elsif !content.strip.empty?
        padding = content[/\A */].length
        if padding >= list_indent
          content = content[list_indent..-1]
        else
          list_indent = 0
        end
      end

      if (opening = content.match(/\A {0,3}(`{3,}|~{3,})(.*)$/)) &&
          (opening[1][0] != "`" || !opening[2].include?("`"))
        fence = opening[1]
        quoted_fence = quoted
        blank = true
        next "\n"
      end

      if (blank || indented) && content.match?(/\A(?: {4}|\t)/)
        indented = true
        next "\n"
      end

      content, comment, has_code = mask_inline(inline_lines, index, line.length - content.length, content)
      blank = content.strip.empty? && !has_code
      indented = false unless blank
      content
    end.join
  end

  def self.links(body, first_line)
    visible = mask_code_spans(visible_lines(body))
    links = []
    [INLINE_LINK, LINK_DEFINITION].each do |pattern|
      visible.scan(pattern) do
        match = Regexp.last_match
        links << [match[:angled] || match[:bare], first_line + visible[0...match.begin(0)].count("\n")]
      end
    end
    links.sort_by(&:last)
  end
end

class SkillLint
  EXCEPTIONS_PATH = "scripts/skill-link-exceptions.json"
  SPEC_FIELDS = %w[name description license compatibility metadata allowed-tools].freeze
  COPILOT_FIELDS = %w[model effort context disable-model-invocation user-invocable argument-hint].freeze
  EFFORTS = %w[none minimal low medium high xhigh max].freeze
  Header = Struct.new(:fields, :lines, :body, :body_line)

  class HeaderError < StandardError
    attr_reader :line, :rule

    def initialize(line, message, rule: "spec/frontmatter")
      super(message)
      @line = line
      @rule = rule
    end
  end

  class ToolError < StandardError; end

  def initialize(root)
    @root = File.realpath(root)
    listed, error, status = Open3.capture3("git", "--no-pager", "-c", "core.fsmonitor=false",
                                          "-C", @root, "ls-files",
                                          "-z", "--cached", "--others", "--exclude-standard")
    raise ToolError, "Cannot list the repository files: #{error.strip}" unless status.success?

    @files = listed.split("\0").reject { |path| path.split("/").include?("node_modules") }.to_set
    @errors = 0
  end

  def run(readme_index:)
    @exceptions = link_exceptions unless readme_index
    skills = @files.select do |path|
      path.start_with?("skills/") && File.basename(path).casecmp?("SKILL.md") &&
        (!readme_index || (path.count("/") == 2 && File.basename(path) == "SKILL.md")) &&
        present?(absolute(path))
    end.sort
    if skills.empty? && !readme_index
      finding("skills", 1, "repo/inventory", "Add a skill at skills/<name>/SKILL.md.")
    end
    entries = skills.map { |path| check_skill(path, readme_index: readme_index) }
    return 1 unless @errors.zero?

    puts(readme_index ? JSON.generate(entries) : "ok: #{skills.size} skill(s) linted")
    0
  end

  private

  def absolute(path)
    File.join(@root, path)
  end

  def present?(path)
    File.symlink?(path) || File.exist?(path)
  end

  def finding(path, line, rule, message, severity: "error")
    @errors += 1 if severity == "error"
    warn "#{path}:#{line}: #{severity} [#{rule}] #{message}"
  end

  def relative_path?(path)
    path.is_a?(String) && !path.empty? &&
      !path.match?(/[\\[:cntrl:]]/) && path.split("/", -1).none? { |part| ["", ".", ".."].include?(part) }
  end

  def link_exceptions
    path = absolute(EXCEPTIONS_PATH)
    return {} unless present?(path)
    raise ToolError, "#{EXCEPTIONS_PATH} must be a regular file." unless File.lstat(path).file?

    exceptions = JSON.parse(File.read(path, encoding: "UTF-8"))
    unless exceptions.is_a?(Hash) && exceptions.all? do |source, targets|
      relative_path?(source) && source.start_with?("skills/") && File.basename(source) == "SKILL.md" &&
        targets.is_a?(Array) && targets.all? { |target| relative_path?(target) }
    end
      raise ToolError, "#{EXCEPTIONS_PATH} must map skill paths to arrays of repo-relative paths."
    end
    exceptions
  rescue JSON::ParserError
    raise ToolError, "Fix the invalid JSON in #{EXCEPTIONS_PATH}."
  end

  def field_lines(mapping)
    mapping.children.each_slice(2).each_with_object({}) do |(key, value), lines|
      line = key.start_line + 2
      unless key.is_a?(Psych::Nodes::Scalar) && !lines.key?(key.value)
        raise HeaderError.new(line, "Use unique string keys in the YAML mapping.")
      end
      if key.value == "<<" && !value.is_a?(Psych::Nodes::Scalar)
        raise HeaderError.new(line, "Write fields directly instead of using a YAML merge key.", rule: "repo/frontmatter-data")
      end
      lines[key.value] = line
      field_lines(value) if %w[metadata credits].include?(key.value) && value.is_a?(Psych::Nodes::Mapping)
    end
  end

  def read_header(path)
    source = File.read(absolute(path), encoding: "UTF-8")
    raise HeaderError.new(1, "Save this skill as UTF-8.") unless source.valid_encoding?

    lines = source.lines
    closing = lines.each_index.find { |index| index.positive? && lines[index].chomp == "---" }
    unless lines.first&.chomp == "---" && closing
      raise HeaderError.new(1, "Open and close the YAML frontmatter with a line containing only '---'.")
    end

    yaml = lines[1...closing].join
    documents = Psych.parse_stream(yaml).children
    mapping = documents.first&.root
    unless documents.size == 1 && mapping.is_a?(Psych::Nodes::Mapping)
      raise HeaderError.new(2, "Write one YAML mapping in the frontmatter.")
    end

    locations = field_lines(mapping)
    fields = Psych.safe_load(yaml, aliases: false)
    raise HeaderError.new(2, "Use string keys in the YAML mapping.") unless fields.keys.all? { |key| key.is_a?(String) }

    Header.new(fields, locations, lines[(closing + 1)..-1].join, closing + 2)
  rescue Psych::SyntaxError => error
    raise HeaderError.new(error.line + 1, "Fix the invalid YAML: #{error.problem}.")
  rescue Psych::Exception
    raise HeaderError.new(2, "Use plain YAML data, without aliases or object tags.", rule: "repo/frontmatter-data")
  end

  def check_skill(path, readme_index:)
    if File.basename(path) != "SKILL.md"
      return finding(path, 1, "spec/filename", "Use the exact filename SKILL.md.")
    end
    if path.count("/") < 2
      return finding(path, 1, "repo/layout", "Put SKILL.md inside a skill directory under skills/.")
    end
    unless File.lstat(absolute(path)).file? && File.realpath(absolute(path)) == absolute(path)
      return finding(path, 1, "repo/file-type", "Use a regular SKILL.md file, not a symlink.")
    end

    header = read_header(path)
    fields = header.fields
    name = fields["name"]
    description = fields["description"]
    expected = File.basename(File.dirname(path))
    name_ok = bounded_string?(name, 64) && name == name.downcase &&
      name.match?(/\A[[:alnum:]]+(?:-[[:alnum:]]+)*\z/) && name == expected
    field(path, header, "spec", "name", name_ok,
          "Use the directory name (1-64 lowercase alphanumeric characters; single hyphens between groups).")
    field(path, header, "spec", "description", bounded_string?(description, 1024),
          "Write a description string of 1-1024 characters.")
    if readme_index
      return { name: name, description: description, userInvoked: fields["disable-model-invocation"] == true }
    end

    check_fields(path, header)
    SkillMarkdown.links(header.body, header.body_line).each { |target, line| check_link(path, line, target) }
    if header.body.lines.size > 500
      finding(path, header.body_line, "guidance/body-length",
              "Keep the body to 500 lines by moving supporting material into references.", severity: "warning")
    end
  rescue HeaderError => error
    finding(path, error.line, error.rule, error.message)
  end

  def bounded_string?(value, limit)
    value.is_a?(String) && !value.strip.empty? && value.length <= limit
  end

  def field(path, header, profile, name, valid, message)
    finding(path, header.lines.fetch(name, 1), "#{profile}/#{name}", message) unless valid
  end

  def check_fields(path, header)
    fields = header.fields
    (fields.keys - SPEC_FIELDS - COPILOT_FIELDS).each do |name|
      finding(path, header.lines.fetch(name), "repo/header-field",
              "Remove the unsupported frontmatter field #{name.inspect}.")
    end
    if fields.key?("compatibility")
      field(path, header, "spec", "compatibility", bounded_string?(fields["compatibility"], 500),
            "Use a compatibility string of 1-500 characters.")
    end
    if fields.key?("metadata")
      metadata = fields["metadata"]
      valid = metadata.is_a?(Hash) && metadata.all? do |key, value|
        key.is_a?(String) && (value.is_a?(String) ||
          (key == "credits" && value.is_a?(Hash) &&
            value.all? { |credit, text| credit.is_a?(String) && text.is_a?(String) }))
      end
      field(path, header, "spec", "metadata", valid,
            "Use string metadata values; the upstream credits record may map strings to strings.")
    end
    if fields.key?("allowed-tools")
      tools = fields["allowed-tools"]
      field(path, header, "spec", "allowed-tools", tools.is_a?(String) && tools.match?(/\A\S+(?: +\S+)*\z/),
            "Use a space-delimited allowed-tools string.")
    end
    { "license" => "spec", "argument-hint" => "copilot" }.each do |name, profile|
      value = fields[name]
      if fields.key?(name)
        field(path, header, profile, name, value.is_a?(String) && !value.strip.empty?,
              "Use a nonempty string for #{name}.")
      end
    end
    %w[disable-model-invocation user-invocable].each do |name|
      if fields.key?(name)
        field(path, header, "copilot", name, [true, false].include?(fields[name]), "Use true or false for #{name}.")
      end
    end

    model = fields["model"]
    field(path, header, "copilot", "model", model.is_a?(String) && model.match?(/\A[a-z0-9][a-z0-9.-]*\z/),
          "Project the Copilot model ID from the scorecard.")
    effort_ok = fields.key?("effort") && (fields["effort"].nil? || EFFORTS.include?(fields["effort"]))
    field(path, header, "copilot", "effort", effort_ok,
          "Project a Copilot reasoning effort: #{EFFORTS.join(', ')}, or null for no control.")
    return if model == "auto" && !fields.key?("context")

    context = fields["context"]
    field(path, header, "copilot", "context", context.is_a?(String) && context.match?(/\A[0-9]+[KM]\z/),
          "Project a context size such as 200K or 1M from the scorecard.")
  end

  def inside?(path, directory)
    path == directory || path.start_with?("#{directory}/")
  end

  def packaged?(path)
    relative = path.delete_prefix("#{@root}/")
    return @files.include?(relative) if File.symlink?(path) || File.file?(path)

    File.directory?(path) && @files.any? do |file|
      file.start_with?("#{relative}/") && File.exist?(absolute(file))
    end
  end

  def check_link(source, line, destination)
    raw = CGI.unescapeHTML(destination).gsub(/\\([[:punct:]])/, '\1')
    local_scheme = raw.match?(/\A(?:file:|[a-z]:)/i)
    return if !local_scheme && raw.match?(%r{\A(?:[a-z][a-z0-9+.-]*:|//)}i)

    target = URI::DEFAULT_PARSER.unescape(raw.split(/[?#]/, 2).first.to_s)
    return if target.empty?
    if local_scheme || !target.valid_encoding? || target.match?(%r{\A(?:/|[a-z]:)|[\\[:cntrl:]]}i)
      return finding(source, line, "repo/reference-path",
                     "Use a relative link with forward slashes: #{destination.inspect}.")
    end

    skill_dir = absolute(File.dirname(source))
    unresolved = File.join(skill_dir, target)
    logical = File.expand_path(unresolved)
    relative = logical.delete_prefix("#{@root}/")
    approved = @exceptions.fetch(source, []).include?(relative)
    unless inside?(logical, @root) && (inside?(logical, skill_dir) || approved)
      return finding(source, line, "repo/reference-escape", "Keep #{destination.inspect} within this skill.")
    end

    real = File.realpath(unresolved)
    unless inside?(real, skill_dir) || (approved && logical == real)
      return finding(source, line, "repo/reference-escape", "Keep the resolved target of #{destination.inspect} within this skill.")
    end
    unless packaged?(logical) && packaged?(real)
      finding(source, line, "repo/reference-missing", "Include the target of #{destination.inspect} in the distributable.")
    end
  rescue Errno::ENOENT, Errno::ENOTDIR, Errno::ELOOP
    finding(source, line, "repo/reference-missing", "Fix the missing or dangling target #{destination.inspect}.")
  end
end

if $PROGRAM_NAME == __FILE__
  root = File.expand_path("..", __dir__)
  readme_index = false
  cli = OptionParser.new do |options|
    options.banner = "Usage: ruby scripts/lint-skills.rb [--repo PATH] [--readme-index]"
    options.on("--repo PATH", "Lint the skills in another checkout") { |path| root = path }
    options.on("--readme-index", "Emit top-level skill metadata as JSON for the README generator") { readme_index = true }
    options.on("-h", "--help", "Print usage") { puts options; exit 0 }
  end
  begin
    cli.parse!
    raise OptionParser::InvalidArgument, ARGV.join(" ") unless ARGV.empty?

    exit SkillLint.new(root).run(readme_index: readme_index)
  rescue SkillLint::ToolError, OptionParser::ParseError, SystemCallError => error
    warn "error [tool/validation]: #{error.message}"
    exit 2
  end
end
