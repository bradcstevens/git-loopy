"""Hatchling custom build hook packaging the verified Catalog snapshot (#1077).

Captures ``skills/``, ``profiles/``, and ``LICENSE`` from the reviewed build
inputs without Git metadata or network access, validates them via
:func:`git_loopy.skill_candidate.validate_snapshot_inputs`, and injects:

* For ``wheel`` (``standard`` only): ``git_loopy/_catalog_snapshot/**`` inside
  the built wheel (never written into the editable checkout's ``git_loopy/``).
* For ``sdist``: ``skills/``, ``profiles/``, ``LICENSE``, and ``VERSION`` at the
  sdist root so building a wheel from an extracted sdist needs no outer Git
  checkout and yields the exact same snapshot identity.

Editable wheel builds (``version == "editable"``) deliberately receive no
snapshot injection so an unbuilt editable checkout cannot become an implicit
runtime source.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


def _load_snapshot_module(project_root: Path):
    project_str = str(project_root)
    added = False
    if project_str not in sys.path:
        sys.path.insert(0, project_str)
        added = True
    try:
        import git_loopy.catalog_snapshot as snapshot_mod

        return snapshot_mod
    finally:
        if added and sys.path and sys.path[0] == project_str:
            sys.path.pop(0)


def _discover_snapshot_source_root(project_root: Path) -> Path:
    """Locate the reviewed snapshot input root without falling back to external pins.

    Checks ``project_root`` first (for sdist extractions where ``skills/``,
    ``profiles/``, and ``LICENSE`` sit beside ``pyproject.toml``), then
    ``project_root.parents[1]`` ONLY when ``project_root`` sits at the canonical
    ``<root>/git-loopy/python`` layout.
    """
    local_inputs = (
        project_root / "skills",
        project_root / "profiles",
        project_root / "LICENSE",
    )
    if any(p.exists() or p.is_symlink() for p in local_inputs):
        return project_root

    if (
        len(project_root.parents) >= 2
        and project_root.name == "python"
        and project_root.parent.name == "git-loopy"
    ):
        return project_root.parents[1]

    return project_root


class CatalogSnapshotBuildHook(BuildHookInterface):
    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict[str, Any]) -> None:
        project_root = Path(self.root).resolve()
        if self.target_name == "wheel" and version == "editable":
            # Never inject or materialize a snapshot in an editable checkout.
            return

        snapshot_mod = _load_snapshot_module(project_root)
        source_root = _discover_snapshot_source_root(project_root)

        staging_base = Path(self.directory).resolve() if self.directory else project_root / "build"
        staging_base.mkdir(parents=True, exist_ok=True)
        staging_parent = Path(
            tempfile.mkdtemp(prefix=".snapshot-stage-", dir=str(staging_base))
        )
        try:
            staged_snapshot = staging_parent / snapshot_mod.SNAPSHOT_DIRNAME
            snapshot = snapshot_mod.stage_catalog_snapshot(
                source_root,
                staged_snapshot,
                python_project_dir=project_root,
            )

            force_include = build_data.setdefault("force_include", {})
            if self.target_name == "wheel":
                for file_entry in snapshot.files:
                    src = staged_snapshot / file_entry.path
                    dst = f"git_loopy/{snapshot_mod.SNAPSHOT_DIRNAME}/{file_entry.path}"
                    force_include[str(src)] = dst
                force_include[str(snapshot.manifest_path)] = (
                    f"git_loopy/{snapshot_mod.SNAPSHOT_DIRNAME}/"
                    f"{snapshot_mod.SNAPSHOT_MANIFEST_FILENAME}"
                )
                build_data["_snapshot_staging_parent"] = str(staging_parent)
            elif self.target_name == "sdist":
                for file_entry in snapshot.files:
                    src = staged_snapshot / file_entry.path
                    force_include[str(src)] = file_entry.path
                version_staging = staging_parent / "VERSION"
                version_staging.write_text(f"{snapshot.release_version}\n", encoding="utf-8")
                force_include[str(version_staging)] = "VERSION"
                build_data["_snapshot_staging_parent"] = str(staging_parent)
            else:
                shutil.rmtree(staging_parent, ignore_errors=True)
        except Exception:
            shutil.rmtree(staging_parent, ignore_errors=True)
            raise

    def finalize(
        self,
        version: str,
        build_data: dict[str, Any],
        artifact_path: str,
    ) -> None:
        staging_str = build_data.pop("_snapshot_staging_parent", None)
        if isinstance(staging_str, str) and staging_str:
            shutil.rmtree(staging_str, ignore_errors=True)

    def clean(self, versions: list[str]) -> None:
        return None


def get_build_hook():
    return CatalogSnapshotBuildHook
