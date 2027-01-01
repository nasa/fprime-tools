"""fprime.util.multi_project: run one command in every project folder of a repository

A repository may hold several F´ projects, each a folder whose CMakeLists.txt calls project() and that has its own
settings.ini, build caches and build artifacts. This module finds those project folders below a directory and runs an
ordinary, separate fprime-util command in each one. Nothing is shared between the runs: each folder is one project
with one configuration and one CMake run, exactly as if the user had changed into the folder and run the command.
"""

import configparser
import os
import subprocess
import sys
from pathlib import Path
from typing import List, Tuple

from fprime.fbuild.builder import Build
from fprime.fbuild.settings import EnvironmentVariableInterpolation, IniSettings
from fprime.fbuild.types import FprimeException

EACH_PROJECT_FLAG = "--each-project"
# Commands that may be run in every project folder
EACH_PROJECT_COMMANDS = ["generate", "build", "check", "purge"]
# Directories that never hold project folders: build caches and build artifacts
PRUNED_DIRECTORY_PREFIXES = ("build-fprime-", "build-artifacts")


class NoProjectFoldersException(FprimeException):
    """No project folders were found below the scanned directory"""


def is_project_folder(path: Path) -> bool:
    """Check if the path is a project folder: CMakeLists.txt calling project() beside a settings.ini"""
    list_file = path / "CMakeLists.txt"
    if not list_file.is_file() or not (path / IniSettings.DEF_FILE).is_file():
        return False
    try:
        text = list_file.read_text(encoding="utf8")
    except (OSError, UnicodeDecodeError):
        return False
    return Build.VALID_CMAKE_LIST.search(text) is not None


def _is_pruned(path: Path) -> bool:
    """Check if a directory below the scanned directory is skipped without looking inside

    Skipped are hidden directories, build caches and build artifacts, Python virtual environments, and nested git
    repositories (submodules and clones), which is how the framework and libraries are normally kept in a project.
    """
    name = path.name
    return (
        name.startswith(".")
        or name.startswith(PRUNED_DIRECTORY_PREFIXES)
        or (path / "CMakeCache.txt").exists()
        or (path / "pyvenv.cfg").exists()
        or (path / ".git").exists()
    )


def _find_candidates(base: Path) -> List[Path]:
    """Walk down from base collecting project folders, never looking inside a project folder"""
    if is_project_folder(base):
        return [base]
    candidates = []
    for current, directories, _ in os.walk(base):
        descend = []
        for name in sorted(directories):
            path = Path(current) / name
            if _is_pruned(path):
                continue
            if is_project_folder(path):
                candidates.append(path)
            else:
                descend.append(name)
        directories[:] = descend
    return candidates


def _dependency_locations(project: Path) -> List[Path]:
    """Framework and library locations a project folder names in its settings.ini"""
    settings_file = project / IniSettings.DEF_FILE
    parser = configparser.ConfigParser(interpolation=EnvironmentVariableInterpolation())
    locations = []
    try:
        parser.read(settings_file)
        for key in ["framework_path", "library_locations"]:
            locations.extend(
                IniSettings.read_safe_path(parser, "fprime", key, settings_file, False)
            )
    except (configparser.Error, OSError, ValueError):
        # A settings.ini that cannot be read is reported by the command run in that folder
        return []
    return locations


def find_project_folders(base: Path) -> Tuple[List[Path], List[Path]]:
    """Find the project folders at or below base

    A project folder is a directory whose CMakeLists.txt calls project() and that holds a settings.ini. The scan does
    not look inside a project folder, so projects nested in another project are not found. A candidate that is, or is
    inside, the framework or a library of another candidate (framework_path and library_locations in that candidate's
    settings.ini) is not a project folder of the repository and is excluded.

    Args:
        base: directory to scan

    Returns:
        tuple of sorted project folders, and sorted excluded framework and library candidates
    """
    base = base.resolve()
    candidates = _find_candidates(base)
    excluded = set()
    for owner in candidates:
        for location in _dependency_locations(owner):
            excluded.update(
                candidate
                for candidate in candidates
                if candidate != owner
                and (candidate == location or location in candidate.parents)
            )
    projects = [candidate for candidate in candidates if candidate not in excluded]
    return sorted(projects), sorted(excluded)


def strip_each_project_flag(args: List[str]) -> List[str]:
    """Remove the --each-project flag (or an abbreviation of it) from the arguments, leaving --pass-through alone"""
    stripped = []
    for index, arg in enumerate(args):
        if arg == "--pass-through":
            stripped.extend(args[index:])
            break
        if len(arg) > 2 and EACH_PROJECT_FLAG.startswith(arg):
            continue
        stripped.append(arg)
    return stripped


def _display(path: Path, base: Path) -> str:
    """Path of a project folder as shown to the user: relative to the scanned directory"""
    return os.path.relpath(path, base)


def run_each_project(parsed, args: List[str]) -> int:
    """Run the fprime-util command in every project folder below the working directory

    Each project folder gets its own fprime-util process run in that folder with the user's arguments, less
    --each-project. A failure does not stop the remaining folders. A summary of every folder is printed at the end.

    Args:
        parsed: parsed arguments of this invocation
        args: arguments of this invocation, as supplied on the command line

    Returns:
        0 when the command passed in every project folder, otherwise 1
    """
    base = Path.cwd()
    command = f"{os.path.basename(sys.argv[0])} {parsed.command}"
    projects, excluded = find_project_folders(base)
    if parsed.verbose:
        for path in excluded:
            print(f"[INFO] Not a project folder (framework or library): {path}")
    if not projects:
        raise NoProjectFoldersException(
            f"No project folders found in: {base}. A project folder holds a settings.ini and a "
            f"CMakeLists.txt that calls project()"
        )
    child_args = strip_each_project_flag(args)
    names = [_display(path, base) for path in projects]
    print(f"[INFO] Running '{command}' in {len(names)} project folder(s):")
    for name in names:
        print(f"[INFO]   {name}")

    failures = {}
    for index, (name, path) in enumerate(zip(names, projects), start=1):
        print(f"[INFO] [{index}/{len(names)}] Running '{command}' in: {name}")
        sys.stdout.flush()
        sys.stderr.flush()
        status = subprocess.run(
            [sys.executable, "-m", "fprime.util", *child_args], cwd=path
        ).returncode
        if status != 0:
            failures[name] = status
            print(
                f"[ERROR] '{command}' failed in project folder: {name} (exit code {status})",
                file=sys.stderr,
            )
            sys.stderr.flush()

    print(f"[INFO] Results of '{command}' in {len(names)} project folder(s):")
    for name in names:
        print(f"[INFO]   {'FAILED' if name in failures else 'PASSED'}  {name}")
    if failures:
        print(
            f"[ERROR] '{command}' failed in {len(failures)} of {len(names)} project folder(s): "
            f"{', '.join(failures)}",
            file=sys.stderr,
        )
        return 1
    return 0
