# `git-loopy-tui` — the Rust Dashboard

One Cargo package with two targets:

- an **embeddable library** (`git_loopy_tui`) that turns the shared git-loopy
  Event stream into the renderer-neutral semantic Dashboard view *and* draws
  that view, and
- a **thin binary** (`git-loopy-tui`) that is nothing but transport around that
  library.

The split matters because the same core has two consumers (ADR-0013): the shell
and PowerShell Orchestrators launch the standalone binary and feed it Events,
while the future Rust Orchestrator embeds the library in-process. Neither may
get its own behavior, so every semantic *and presentational* decision lives in
the library; the binary owns only argument parsing, stdin, stdout, and the
terminal it draws on.

## What the library does

```rust
use git_loopy_tui::{
    project_run_view, DashboardState, Event, IssueRef, RunInputs,
    TerminalCapabilities, Timestamp, ViewContext, Zone,
};

let mut state = DashboardState::new(RunInputs {
    model: Some("gpt-5.6-sol".into()),
    reasoning_effort: Some("high".into()),
});
for line in trace.lines() {
    if let Some(event) = Event::from_jsonl_line(line) {
        state.apply(&event);
    }
}

let view = project_run_view(
    &state,
    &ViewContext {
        now: Timestamp::parse_rfc3339("2026-05-16T00:00:05Z").unwrap(),
        now_monotonic: None,
        zone: Zone::from_offset_minutes(-360),
        capabilities: TerminalCapabilities::default(),
    },
    &IssueRef::number(42),
);
```

`DashboardState` is a pure reducer over decoded Events; `project_run_view` is a
pure projection. Everything ambient is a parameter:

- **the instant** — `ViewContext::now`, never the host clock, so a fixture
  snapshot stays reproducible forever;
- **the monotonic reading of that instant** — `ViewContext::now_monotonic`,
  paired with the Events' own `observed_monotonic`, so every *duration* is
  measured on an axis a wall-clock adjustment mid-Run cannot move. Left `None`
  the axis is derived from the trace's first instant, which is what a Run
  without monotonic telemetry has always done;
- **the zone** — a rule set, never the host's `TZ`, so it only ever moves how
  instants are *rendered*, not what was measured. `Zone::from_offset_minutes`
  still pins one fixed offset for a fixture; `Zone::from_rules` carries real
  transitions, so a Run that spans a DST changeover reads each instant at the
  offset that instant was actually under. Resolving the *viewer's* rules is the
  binary's job (ADR-0058) — the library never reads `TZ`, `TZDIR` or
  `/etc/localtime`, it is only handed the result;
- **terminal capabilities** — injected for a renderer to consult and
  semantically inert; two projections of one state are byte-identical no matter
  what the terminal can do.

The library boundary contains no shell, PowerShell, child-process, stdin, or
filesystem assumption. `tests/library_purity.rs` reads the library's own sources
and fails if a new module reintroduces one.

## What the library draws

`draw_frame(frame, &dashboard)` presents a `DashboardFrame` — a view plus the
screen the operator is on, the issue under their cursor, the terminal's
capabilities, and any bounded diagnostics — with [ratatui]. Two screens, each in
a locked band order:

| Screen | Bands |
| --- | --- |
| Dashboard | **Header → Queue → Activity → Summary** |
| Drill-in | **Detail header → Iteration breakdown → Log** |

Capabilities move glyphs and nothing else: a terminal that cannot render Unicode
gets `-`, `|`, `#` and ASCII borders in place of `—`, `•`, `█` and box drawing,
and states the identical facts.

Route cells read the recorded Pickup rather than choosing settings. An explicit
null Dynamic effort displays **not configurable**; the advertised effort `none`
stays `none`. An observed Static no-dial (`effort_configurable` false beside a
present null effort) uses the same wording. An observed deliberate omission
(`true` beside a null effort), an unobserved Static null, and historical records
without an effort retain their backend wording. Absence of the field is not a
dial observation, and the model name is never one.
The prepared Route remains marked **not binding**, with
the full work and selector effort wording in the issue Log when the Queue cell
needs clipping. Explicit null efforts in a proposal survive in the raw projection;
other preparation states make no effort-dial claim. Missing historical fields
remain absent. These displays do not activate routing in the shell or PowerShell
Orchestrators.

The **Queue** is the Run's whole ledger rather than one Iteration's input, so a
row outlives the Iteration that opened it and two Events open one for an issue
nobody has worked yet. `wrapper.afk_ready.collected` carries the authoritative
**Pool**, and it alone retires a still-queued row to `gone` — one authority, one
sweep. `wrapper.pool.refreshed` carries a **Membership read** taken *during* a
unit of work: add-only, authority over nothing, so a ref the core has not seen
opens a `queued` row and every row it already holds is left exactly as it is,
whatever status it carries
([ADR-0042](../../docs/adr/0042-a-membership-read-keeps-the-queue-live.md)).
That is what keeps a backlog deeper than the started **Lanes** visible. A read
that could only partly be named is simply a smaller read — it adds the refs it
did name rather than reporting nothing.

The Status vocabulary is unchanged. An explicit session `ending` on an issue
outcome adds an inline explanation, such as **no-progress · timed out**;
`wrapper.strike` is accounting, never a source for that explanation. Rolling
Lanes read the ending from `wrapper.contribution.end` itself. An **advanced**
row names its observed commits, and a timeout or crash remains visible beside
progress or closure. Missing endings remain absent. A retry clears the Queue's
latest ending and progress counts, while the drill-in retains each finished
attempt's Routed pair, Ending and recorded work, oldest first. The account initially opens
at its oldest attempt; Ctrl-PageUp/Ctrl-PageDown or the wheel over the breakdown
reach every later attempt without moving the Log or the selected issue. A range
on the band and a paging hint indicate overflow. Even a 40×12 terminal retains
one attempt row; resizing clamps the position to the available rows, and changing
issues starts the account at its oldest attempt again. An open attempt stays
active rather than appearing as a finished row.
Commit counts come from existing issue-attributed commit records while work is
live. A sole-issue outcome's reported summary count is authoritative when
present; a modern contribution owns one issue even without normalized
`issues[]` rows, while a multi-issue Wave uses only each issue's own records.
The Queue omits unknown and zero counts rather than adding a measurement or
a wire field.
Observed PR advances likewise appear beside **advanced**, from the issue's
`wrapper.pr.advanced` records or a sole-issue serial summary. An unknown commit
count never implies that a PR advanced.

The per-issue **Log** and its **Activity window** include the Python Runner's
`assistant.message`, `assistant.reasoning` and `tool.call` Events, whether
attributed by `lane_issue`, a contribution triple, or the serial Active issue.
Messages retain their lines; non-empty reasoning opens with `✻ Thinking:`;
tools show compact arguments or `◇ skill <name>`. Legacy `agent.output`
rendering is unchanged. Tool values use Python-style floating-point exponents
and escaped nonprintable characters in nested strings. Printability follows
Python 3.13's Unicode 15.1 categories (C and Z are escaped, except ASCII space),
not Rust's debug escaping, which also escapes printable combining marks on
newer toolchains. This keeps dictionary keys and nested values stable across
Rust versions, including combining marks and variation selectors. Regenerate
the dependency-free category table with Python 3.13:
`python3 git-loopy/tui/scripts/generate_python_printable.py --write` from the
repository root (`--check` verifies it without writing). Changing the Unicode
baseline is an explicit compatibility change; do not regenerate with a
different Unicode version. JSON decoding still uses
the existing numeric range: integers outside signed/unsigned 64-bit bounds
can lose precision before formatting. Exact arbitrary-precision integer parity
requires a separate decoder/dependency decision.

### Navigation

`DashboardSession` owns selection, pointer hit-testing, and view positions.
`main.rs` only maps terminal reports to `Key` and `Pointer` inputs.

| Intent | Controls |
| --- | --- |
| Move through the Queue | `↑`/`k`, `↓`/`j`, `Home`/`g`, `End`/`G` |
| Open the selected issue | `Enter`, `→`, `l` |
| Open a visible issue | Click anywhere inside its Queue row |
| Back to the Dashboard | `Esc`, `Backspace`, `←`, `h` |
| Scroll the Queue or open Log by a page | `PageUp`, `PageDown` |
| Scroll the Activity tail or drill-in attempt account without changing focus | `Ctrl-PageUp`, `Ctrl-PageDown` |
| Resume following the Log and Activity tails | `f` |
| Stop the attached Run | `s` (again to escalate; not Quit) |
| Quit | `q`, `Ctrl-C`, `Ctrl-D` |

`s` writes a Stop request beside the attached Run's control artifact and leaves
this client attached, so the Wind-down is visible here. It does not Stop a
Dashboard that is not attached. `q` is **Detach**: it hands this terminal back
and leaves the Run and every other client unchanged. It is not **Stop**.

`git-loopy attach <run-id>` is the public entry that starts this helper against
a Run the operator did not launch. A missing helper is diagnosed, and that
client stays attached through the line printer. This helper exiting non-zero
is a **Dashboard fault**: the terminal is restored and that client stays
attached through the same line printer. The helper is not restarted. Neither
case is **Detach** or **Stop**. Navigation in this helper writes nothing the
Run or another client can see.

The cursor holds an **issue, not a row**. The Queue groups active before queued
before history, so a row moves the moment an issue is activated, and a
positional cursor would silently retarget under the operator's hands.

A Queue click opens the issue's Log on release, provided the pointer has not
dragged and the same issue is still under it. Borders, column headings and
empty rows are not click targets. Activity-header clicks still collapse or
restore the band, and dragging that header only resizes it.
Back returns to the Dashboard. No double-click timer or host clock is involved.
Activity window headers display facts; they are not navigation targets.

The wheel scrolls the **Queue**, **Log**, **Activity** tail, or drill-in attempt account under the pointer
without changing the selected issue or any Run facts. Log and Activity positions
are independent: scrolling away from the bottom pauses following, and reaching
the bottom resumes it. `f` restores following without needing a mouse.
`Ctrl-PageUp`/`Ctrl-PageDown` also reach output before an Active issue is named,
when there is no issue Log to open. Existing
arrow/Home/End bindings still select issues, including while a Log is open.

The Activity band's header still owns drag-to-resize and click-to-collapse; wheel input
never resizes it or steals a held handle. `a` and `Shift-Up`/`Shift-Down` keep the
same controls available without mouse reporting.

Each **Activity window** names its Agent's issue, **Task type**, **Routed pair**,
**Context fill** (the ten-cell bar and any non-default context tier), and live
**Subagent** count. These are observations from Pickup and that Agent's events,
not the Run's configured defaults. An observed empty Task-type list says
`unlabelled`; an unread or unpublished value says `—` (`-` in ASCII). In
particular, a member that publishes no Subagent lifecycle reports `—`, not zero.
The consumer accepts additive lifecycle observations without introducing a new
producer.

Lane windows stay in slot order and re-label on refill, resetting the new
Agent's measurements and follow position without disturbing its siblings. A
finished tail lingers dimmed; Integration recovery has a separate, last window
and never borrows the Lane's Routed pair. Wheel scrolling is window-local, while
`f` resumes every tail. Fact segments wrap at 80 columns before dropping a value;
when the operator reduces the band's height, tails give way to headers, then to
`+N more Lanes`. **Collapsed** keeps the Active issue and its pair in the band's
one-row handle. None of this changes the Queue's columns or drop order.

### Narrow terminals

Above the floor, reduction gives up whole facts in importance order rather than
truncating one: Queue, Summary and Iteration-breakdown columns drop from the
least decisive, and the Header sheds its run id before its model and its context
gauge before its status. `strikes 0/` and `strikes 0/3` look alike at a glance
and mean different things, so nothing is ever cut mid-word. Below **40×12** the
whole layout is replaced by an unbordered ASCII state naming the size it has,
the size it needs, and the `--render`-free way out.

### Input the operator did not send

`drive_dashboard` runs the whole loop against two injected seams — a
`DashboardSurface` (anything that can be drawn on and handed back) and an
iterator of `Input` — so the behaviour the operator depends on is drivable with
no TTY at all:

- a frame before the first Event, so an idle Run is still visible;
- a frame per readable line, with an unreadable one skipped rather than fatal;
- **a final frame at end of input**, so the last state stays on screen; and
- the surface handed back exactly once, on every path including failure.

`InputQueue` is the bounded channel between the readers and the loop. Structural
input — trace lines, key presses, the end of the trace — is **never dropped**: a
full buffer hands it straight back and the reader waits, which pushes back on
the pipe instead of losing a Run's history. Only *render-only* deltas may
coalesce to the newest value, and only three qualify: a context-window sample, a
resize, and a clock tick. None of them changes what the Run did.

Unusable telemetry leaves a bounded diagnostic — `input 12 unreadable` in the
Header, with one truncated example kept on the session — rather than a stream
scrolling the Run out of view. An *unknown* Event type is not a diagnostic: it
decodes, reduces to nothing, and is simply skipped.

`main.rs` supplies the real surface and the real readers: a dedicated thread
owning standard input so a slow frame can never stall the Orchestrator's pipe,
or an attach-mode follower that replays a local trace from byte zero and keeps
polling it after temporary EOF until `wrapper.run.end` or control-lock release.
A second thread reads the *controlling terminal* (`/dev/tty`, or `CONOUT$` on
Windows) so the keyboard and the trace never contend for a byte, and a
half-second tick keeps elapsed timers moving through a quiet stretch.
`crossterm` — raw mode, the alternate screen, the cursor — appears only there,
guarded by a `Drop` **and** a panic hook, so raw mode never follows the operator
out.

[ratatui]: https://ratatui.rs

## What the binary does

```
git-loopy-tui [--render] [--render-at INSTANT] [--render-at-monotonic S] \
              [--utc-offset-minutes N] [--issue REF] [--model NAME] \
              [--reasoning-effort LEVEL] \
              < events.jsonl
git-loopy-tui --attach TRACE --control CONTROL \
              [--utc-offset-minutes N] [--issue REF] [--model NAME] \
              [--reasoning-effort LEVEL]
git-loopy-tui --schema-version
```

Reads a JSONL Event trace and, **by default**, writes the projected semantic
view as JSON. Rendering is opt-in through `--render`, which draws the live
Dashboard on the controlling terminal instead and exits `0` at end of input or
when the operator quits. Attach mode (`--attach` + `--control`) draws that same
client from a local trace file, replays from the start, ignores temporary EOF,
and exits only when the trace records `wrapper.run.end`, the control lock
releases, or the operator quits the client.
There is one exception to exiting at the end of input. An **Unbound Run** ends
`empty_pool`, `all_blocked` or `all_skipped` without ever binding an issue. For
one of those, both `--render` and attach mode are **held** (#642): a "no workable
issues" notice names the reason, and the Dashboard stays up until the operator
quits. The notice covers the Queue, or sits at the foot of a drill-in. It names
the exclusions that emptied a Pool, the blockers outside the Pool, the pull
requests to merge beside those blockers, or each refusal kind with its count.
`GIT_LOOPY_TUI_REPOSITORY` (`owner/repo`)
separates a blocker outside the Pool from a member. It is a private channel from
the launcher to the helper, not operator Config. The Python attach client sets it
to the repository `gh` reads, or removes it when none resolves. Without it,
every blocker is named. It is an environment variable rather than an option
because an older helper would reject an option it does not know, and ADR-0052
lets a launcher attach an older helper.
Without the hold, such a Run would flash an empty Queue for a few seconds and
hand the terminal back with no explanation. `conformance/unbound-run-notice.json`
pins which Runs earn the notice and its exact lines.
On Unix, keyboard/mouse input and cursor-position replies come from the
controlling terminal even when stdin is a trace pipe or `/dev/null`. The helper
enables Crossterm's `use-dev-tty` backend so redirected input cannot leave startup
waiting on a blank alternate screen.
The pipeline default is deliberate: a caller that only wants the view must not
need a terminal, and the JSON path is the anti-drift control that proves the
binary adds no behaviour of its own.

### Which clock an operator reads

Human-facing wall-clock times are the *viewing* machine's, resolved per instant
(ADR-0058). The binary reads the viewer's zone once at startup — `TZ` first,
whether it names a zone (`America/Denver`, searched under `TZDIR` and the
conventional `zoneinfo` directories) or is a POSIX specification
(`MST7MDT,M3.2.0,M11.1.0`), then `/etc/localtime` on Unix or the native Windows
timezone configuration and its recorded annual rules — and hands the resulting
**rules** to the library. Because they are rules rather than one sampled
offset, a Run that crosses a DST changeover shows each instant at the offset it
happened under, not at the offset the Dashboard started under.

`--utc-offset-minutes N` overrides that with one fixed offset and is honoured
exactly as given, including `0`. It is what fixtures and the Conformance
adapters pass, and it stays available to an operator who wants a pinned clock.

Routing preparation, expiry, reuse, and evidence times follow these same rules
in both the projected fields and Log text; dates and numeric offsets stay visible.
Windows needs no IANA database for normal launch: its native historical rules
are resolved at the executable boundary, not inside the pure core.

Where no zone can be resolved, the binary says so on stderr, the Dashboard header
carries `times in UTC — local zone unresolved`, and instants render in UTC. The
one outcome that is refused is a UTC instant shown as though it were local.
Setting `TZ` to a POSIX specification or passing `--utc-offset-minutes` gives
such a host a correct clock.

`--schema-version` prints the compatibility probe and exits without reading
standard input, so an Orchestrator can decide whether to launch this helper
before committing a trace to it:

```json
{
  "name": "git-loopy-tui",
  "version": "0.11.3",
  "min_event_schema_version": 1,
  "max_event_schema_version": 1,
  "wrapper_contract_version": "2.24"
}
```

An unreadable line is skipped rather than fatal — unusable telemetry never
blocks a render — and malformed usage exits `2`, matching the family's locked
CLI framing. Presentation input that fails *unrecoverably* (the trace pipe
breaks, or no terminal can be opened) exits `1` after naming the reason on
standard error, and writes nothing at all to standard output: the Run's stdout
belongs to the Orchestrator, and a viewer's failure must never look like the
Run's.

## Conformance

The suite's oracle is the shared, language-neutral fixture
[`../conformance/dashboard-insights.json`](../conformance/dashboard-insights.json)
— the *same* file Python's `test_conformance.py` drives. Neither member is the
other's oracle, so the two cannot drift toward each other:

| Test | Pins |
| --- | --- |
| `tests/dashboard_conformance.rs` | Every fixture case × snapshot: band inventory and order, Queue columns and ordering, scopes, placeholders, unavailable measurements, Iteration history, drill-in |
| `tests/injected_environment.rs` | Capabilities are inert; the zone moves only rendering; elapsed comes from the injected instant |
| `tests/additive_compatibility.rs` | An unmodelled Event type and unknown fields still reduce to the same view, including beside an add-only Membership read |
| `tests/library_purity.rs` | The library reaches for nothing the caller did not supply |
| `tests/viewer_local_time.rs` | Human-facing instants use the viewer's zone, resolved per instant, through the real executable; canonical UTC records and durations are untouched |
| `tests/binary_seam.rs` | The binary is a thin shell over the library, through the real process boundary, and malformed attach CLI usage still exits `2` |
| `tests/dashboard_render.rs` | What each Dashboard band says, read back from the fixture; ASCII fallback; the end-of-input frame and single restoration; whole-frame layout snapshots |
| `tests/drill_in_render.rs` | What each drill-in band says, read back from the fixture; the locked band order; ASCII fallback; whole-frame layout snapshot |
| `tests/navigation.rs` | Moving, opening, returning, and quitting; selection held by issue rather than row |
| `tests/responsive_render.rs` | Column and Header reduction in importance order, never mid-word; the minimum-size state; narrow and below-floor snapshots |
| `tests/bounded_input.rs` | Structural input is never dropped; only render-only deltas coalesce, to the newest value |
| `tests/run_loop.rs` | Quitting, ticks, an unrecoverable read, bounded diagnostics, and restoration on every exit path |
| `tests/unbound_run_notice.rs` | Every `unbound-run-notice.json` case: an Unbound Run holds the Dashboard with the fixture's lines plus the caller's hint until the operator quits, and on a drill-in too; every other Run end still closes it |
| `tests/log_guarantees.rs` | Logs are bounded per issue, retain pre-activation output with its own instants, and span Iterations |
| `tests/semantic_view.rs` | The shared `agent_log_parity` case matches Python's `LiveRunState` for Lane, contribution-triple and serial Agent Events, including tool-value formatting and legacy output |
| `tests/rolling_dashboard_conformance.rs` | Every rolling fixture snapshot, including the Lane Agent's Log and Activity window |
| `src/main.rs` unit tests | Attach parsing, replay from byte zero, temporary-EOF polling, run-end termination, and control-lock termination |
| `tests/standalone_helper.rs` | `--schema-version` answers without reading stdin; `--render` selects the terminal; a mostly-unreadable trace still finishes, silently on stdout; the projection stays the default |

The rendering tests draw through ratatui's `TestBackend` and normalize the
buffer to a text grid, so they are deterministic and need no terminal. Cell
*contents* are asserted against values read back out of the fixture rather than
recomputed, and the whole-frame grids under `tests/snapshots/` pin layout only.
Re-bless them after an intended layout change and read the diff:

```bash
GIT_LOOPY_TUI_BLESS=1 cargo test --manifest-path git-loopy/tui/Cargo.toml
```

```bash
cargo test --manifest-path git-loopy/tui/Cargo.toml
```

CI runs this, `cargo fmt --check`, and `cargo clippy -- -D warnings` in the
Runner family gate (`.github/workflows/runner-family-gate.yml`).

## Release artifacts

A tagged Release publishes seven prebuilt helpers, built by
[`.github/workflows/tui-release.yml`](../../.github/workflows/tui-release.yml)
from pinned cargo-dist `0.32.0`:

| Target | Runner | Built |
| --- | --- | --- |
| `aarch64-apple-darwin` | `macos-15` | natively |
| `x86_64-apple-darwin` | `macos-15-intel` | natively |
| `x86_64-pc-windows-msvc` | `windows-2022` | natively |
| `x86_64-unknown-linux-gnu` | `ubuntu-22.04` | natively |
| `x86_64-unknown-linux-musl` | `ubuntu-22.04` | natively (statically linked, so it runs on the glibc runner that produced it) |
| `aarch64-unknown-linux-gnu` | `ubuntu-22.04` | cross, in a container |
| `aarch64-unknown-linux-musl` | `ubuntu-22.04` | cross, in a container |

Windows arm64, 32-bit ARM Linux, and FreeBSD are **deferred by name** in
[`../conformance/tui-artifacts.json`](../conformance/tui-artifacts.json) rather
than silently absent, so an operator on one of them reads why instead of the
same "no artifact" sentence a typo would produce.

The archives are named `git-loopy-tui-<target>.tar.xz` (`.zip` on Windows) with
no version in the filename — a Release addresses its artifacts by tag, and a
filename that repeated the version would give a mismatched download two ways to
look right. Identity is proven three other ways instead: a published
`.sha256` beside every archive, a GitHub artifact attestation, and the helper's
own `--version`, which reports the single distribution Release version
([ADR-0016](../../docs/adr/0016-single-distribution-release-version.md)).

Before publication each artifact is verified through
`python -m git_loopy.tui_release`. A natively built one is *run*: it must claim
this Release, accept this Event schema, drain a minimal Run-start/Run-end trace,
and exit cleanly. A cross-built one cannot execute on its release runner, so its
job proves build and metadata identity and says so rather than pretending it ran.
Publication is all-or-nothing — an incomplete set leaves one platform's installer
resolving a name that 404s.

## Homebrew

```console
$ brew tap bradcstevens/git-loopy
$ brew install git-loopy-tui
$ brew upgrade git-loopy-tui
```

The tap installs the **stable** Release only, on the four platforms Homebrew
runs on. It publishes no bytes of its own: the formula points at the archives a
tagged Release already verified, attested, and attached, and at the `.sha256`
each of them was published with.

| Homebrew platform | Artifact |
| --- | --- |
| `on_macos` + `on_arm` | `git-loopy-tui-aarch64-apple-darwin.tar.xz` |
| `on_macos` + `on_intel` | `git-loopy-tui-x86_64-apple-darwin.tar.xz` |
| `on_linux` + `on_arm` | `git-loopy-tui-aarch64-unknown-linux-gnu.tar.xz` |
| `on_linux` + `on_intel` | `git-loopy-tui-x86_64-unknown-linux-gnu.tar.xz` |

The other three published artifacts are excluded **by name** in
[`../conformance/homebrew-tap.json`](../conformance/homebrew-tap.json) rather
than silently absent: Homebrew does not run on Windows, and Homebrew on Linux
runs against the host glibc, so the musl builds are the installers' answer rather
than the tap's.

**A Homebrew helper is a `PATH` helper** — rank 2 in the
[selection order](../shell/README.md#the-live-interface-git-loopy-tui). That is
the operative difference from
[`install.sh`](../shell/README.md#optional-installsh--the-launcher-and-the-live-interface)
and [`install.ps1`](../powershell/README.md), which stage a *clone-local* helper
at `.git-loopy/bin/git-loopy-tui`:

- A clone in this repository that has staged its own helper keeps using it. The
  Homebrew one is never reached, however much newer it is.
- A `brew`-installed helper whose Release differs from the clone's earns a
  **warning** and still runs, because it is a separate installation rather than
  part of this clone's distribution.
- Compatibility is decided by `git-loopy-tui --schema-version`, not by the
  Release version, in both cases. A helper that fails that probe is never
  started and the Run stays in plain text.

So `brew install git-loopy-tui` is the right route for driving *several* clones,
or for a clone you never ran an installer in. Inside one clone that already
staged a helper, upgrade the clone rather than the tap.

**What the channel proves.** The formula is generated by
`python -m git_loopy.homebrew render` from the completed Release and then read
back by `python -m git_loopy.homebrew verify`, which refuses it unless every one
of these holds:

- the version it declares is the version that Release published;
- every URL resolves through the one shared download template, from
  `https://github.com/bradcstevens/git-loopy/releases/download/` and nowhere
  else;
- each platform fetches *that platform's* artifact, not another one from the
  same Release;
- every `sha256` is the digest the Release published for those exact bytes;
- no covered platform is missing;
- the formula still runs `git-loopy-tui --version` in `brew test` and requires
  the published version — the one check that happens on your machine rather than
  in CI.

The Release must also be *marked* stable, not merely versioned so. `brew install`
resolves "the stable Release" without naming a version, and the prerelease flag
is what an operator sees, is applied by a separate workflow, and stays editable
afterwards — so the tap reads it back rather than inferring it, and refuses a
Release whose marking and version disagree.

## winget and Scoop

```console
$ winget install bradcstevens.git-loopy-tui
$ winget upgrade bradcstevens.git-loopy-tui
```

```console
$ scoop bucket add git-loopy https://github.com/bradcstevens/scoop-git-loopy
$ scoop install git-loopy-tui
$ scoop update git-loopy-tui
```

Both Windows channels install the **stable** Release only, and both install the
same artifact — `git-loopy-tui-x86_64-pc-windows-msvc.zip`, the one target a
Windows package manager runs. The other six published artifacts are excluded
**by name** in
[`../conformance/windows-channels.json`](../conformance/windows-channels.json)
rather than silently absent: Homebrew and `install.sh` carry macOS and Linux.

Neither channel publishes bytes of its own. Both point at the archive a tagged
Release already built, **signed**, verified, attested, and attached, at the
`.sha256` it was published with, and — because on Windows an operator is shown a
publisher rather than a digest — at the Authenticode subject recorded in that
artifact's own `.trust.json` receipt.

**Both are `PATH` helpers** — rank 2 in the
[selection order](../shell/README.md#the-live-interface-git-loopy-tui), exactly
like a Homebrew one, and for the same reason. winget's portable install writes a
shim into `%LOCALAPPDATA%\Microsoft\WinGet\Links`; Scoop writes one into
`~\scoop\shims`. Both directories are on `PATH`, and neither is
`.git-loopy\bin\`:

- A clone that has staged its own helper with `install.ps1` keeps using it. The
  `winget` or `scoop` one is never reached, however much newer it is.
- A channel-installed helper whose Release differs from the clone's earns a
  **warning** and still runs, because it is a separate installation rather than
  part of this clone's distribution.
- Compatibility is decided by `git-loopy-tui --schema-version`, not by the
  Release version, in both cases. A helper that fails that probe is never
  started and the Run stays in plain text.

So a Windows channel is the right route for driving *several* clones, or for a
clone you never ran `install.ps1` in. Inside one clone that already staged a
helper, upgrade the clone rather than the channel.

**What the channels prove.** Both files are generated by `python -m
git_loopy.windows_channels render --channel <winget|scoop>` from the completed
Release and then read back by the matching `verify`, which refuses them unless
every one of these holds:

- the package identifier is the one this project publishes under;
- the version declared is the version that Release published;
- the installer URL resolves through the one shared download template, from
  `https://github.com/bradcstevens/git-loopy/releases/download/` and nowhere
  else, and names *this Release's Windows artifact* rather than another one;
- the digest is the one the Release published for those exact bytes;
- the whole committed text is byte-for-byte the text this Release generates;
- nothing else is in the package's own directory. winget resolves a package from
  every manifest in its version directory, so a file the gate did not read is
  refused by name rather than installed through.

The winget manifests are pushed to this project's fork of the community
repository and opened as a pull request into `microsoft/winget-pkgs`, which is
the repository `winget install` resolves from. The Scoop manifest's pull request
is opened against the bucket you added by name.

Two further checks are asymmetric, because the two formats are:

| Check | winget | Scoop |
| --- | --- | --- |
| Publisher pinned in the committed metadata | yes — `Publisher` is what an operator is shown, and it is proven against the certificate subject the release runner observed | no field exists; the signing identity is proven at the gate instead |
| `--version` proved on the operator's own machine | no hook exists; the pinned digest is the whole of the binding | yes — `post_install` runs the installed helper and compares the whole answer |

Each gap is recorded **by name and reason** in the fixture rather than left
absent, so neither channel is quietly held to the weaker bar of whichever format
has fewer fields. What both share is the gate itself: the Release's Windows
trust receipt must carry a signature *and* a readable publisher before either
manifest is written at all, so an unsigned or unattributable artifact reaches
neither channel.

The Scoop manifest deliberately carries **no `checkver`/`autoupdate`**. Those
let a bucket scrape a new version and rewrite its own URL and hash — the whole
of this channel's job, done by something that never reads the trust receipt and
never checks the Release's marking.

The Release must also be *marked* stable, not merely versioned so, for the same
reason it must be for [Homebrew](#homebrew) — and more sharply here, because a
prerelease is exactly the Release whose Windows artifact the platform-trust gate
allows to be unsigned.

## Dependency floor

`serde`, `serde_json`, and `ratatui` (with default features off, and `crossterm`
as its only backend). The instant and calendar arithmetic in `src/timestamp.rs`
is hand-rolled to keep the dependency surface small for the cross-compiled
release artifacts, and it byte-matches Python's `datetime.isoformat()` because
the fixture's expected values are that format. `serde_json`'s `preserve_order`
feature is load-bearing: it makes the projected band and column order
observable, which the fixture pins.
