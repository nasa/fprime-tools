"""
(test) fprime.util.multi_project:

Tests finding the project folders of a repository and running a command in each of them.
"""

import subprocess
import sys
from pathlib import Path

import pytest

import fprime.util.multi_project
from fprime.fbuild.builder import Build
from fprime.util.cli import parse_args, utility_entry
from fprime.util.multi_project import (
    find_project_folders,
    is_project_folder,
    strip_each_project_flag,
)


def make_project(path: Path, settings: str = None, project_call: bool = True) -> Path:
    """Create a folder with a CMakeLists.txt and, unless settings is False, a settings.ini"""
    path.mkdir(parents=True, exist_ok=True)
    text = f"project({path.name} C CXX)\n" if project_call else "add_subdirectory(a)\n"
    (path / "CMakeLists.txt").write_text(
        f"cmake_minimum_required(VERSION 3.24)\n{text}"
    )
    if settings is not False:
        (path / "settings.ini").write_text(settings or "[fprime]\n")
    return path


def make_framework(path: Path) -> Path:
    """Create a stand-in for a nasa/fprime checkout: a project with a settings.ini and nested projects"""
    (path / "cmake").mkdir(parents=True)
    (path / "cmake" / "FPrime.cmake").touch()
    make_project(path, "[fprime]\nframework_path: .\n")
    make_project(path / "TestDeploymentsProject", "[fprime]\nframework_path: ..\n")
    make_project(path / "cmake" / "test" / "data" / "TestDeployment")
    make_project(path / "googletest", settings=False)
    return path


@pytest.fixture
def repository(tmp_path) -> Path:
    """A repository following the multiple project folder layout: no root project, framework and libraries in lib"""
    make_framework(tmp_path / "lib" / "fprime")
    make_project(tmp_path / "lib" / "lib-a", "[fprime]\nframework_path: ../fprime\n")
    make_project(tmp_path / "lib" / "lib-b", "[fprime]\nframework_path: ../fprime\n")
    (tmp_path / "MyProject" / "Components").mkdir(parents=True)
    (tmp_path / "MyProject" / "CMakeLists.txt").write_text(
        "add_fprime_subdirectory(Components)\n"
    )
    make_project(
        tmp_path / "FlightDeployment",
        "[fprime]\nproject_root: ..\nframework_path: ../lib/fprime\nlibrary_locations: ../lib/lib-a\n"
        "default_toolchain: aarch64-linux\n",
    )
    make_project(
        tmp_path / "SimDeployment",
        "[fprime]\nproject_root: ..\nframework_path: ../lib/fprime\nlibrary_locations: ../lib/lib-b\n",
    )
    return tmp_path


@pytest.fixture
def runs(monkeypatch):
    """Record the per-folder fprime-util runs instead of executing them. Folders named in "fail" exit with 2."""
    recorded = {"calls": [], "fail": set()}

    def fake_run(command, cwd=None, **_):
        recorded["calls"].append((list(command), Path(cwd)))
        status = 2 if Path(cwd).name in recorded["fail"] else 0
        return subprocess.CompletedProcess(command, status)

    monkeypatch.setattr(fprime.util.multi_project.subprocess, "run", fake_run)
    return recorded


def test_is_project_folder(tmp_path):
    """A project folder needs both a CMakeLists.txt calling project() and a settings.ini"""
    assert is_project_folder(make_project(tmp_path / "Project"))
    assert not is_project_folder(make_project(tmp_path / "NoSettings", settings=False))
    assert not is_project_folder(make_project(tmp_path / "Module", project_call=False))
    assert not is_project_folder(tmp_path / "missing")


def test_find_project_folders(repository):
    """Only the project folders of the repository are found, sorted, and not the framework or libraries"""
    projects, excluded = find_project_folders(repository)
    assert projects == [repository / "FlightDeployment", repository / "SimDeployment"]
    assert excluded == [
        repository / "lib" / "fprime",
        repository / "lib" / "lib-a",
        repository / "lib" / "lib-b",
    ]


def test_find_project_folders_never_inside_lib(repository):
    """No project nested in the framework (e.g. Ref's project) is found"""
    projects, _ = find_project_folders(repository)
    assert not [path for path in projects if repository / "lib" in path.parents]


def test_find_project_folders_skips_nested_git_repositories(repository):
    """Submodules and clones are skipped, even when no project folder names them in settings.ini"""
    make_framework(repository / "vendor" / "other-fprime")
    (repository / "vendor" / "other-fprime" / ".git").write_text("gitdir: elsewhere\n")
    projects, excluded = find_project_folders(repository)
    assert projects == [repository / "FlightDeployment", repository / "SimDeployment"]
    assert repository / "vendor" / "other-fprime" not in excluded


def test_find_project_folders_skips_build_output_and_hidden(repository):
    """Build caches, build artifacts, virtual environments and hidden directories are not scanned"""
    make_project(repository / "build-fprime-automatic-native" / "Inner")
    make_project(repository / "build-artifacts" / "Inner")
    make_project(repository / ".hidden" / "Inner")
    make_project(repository / "custom-cache" / "Inner")
    (repository / "custom-cache" / "CMakeCache.txt").touch()
    make_project(repository / "fprime-venv" / "Inner")
    (repository / "fprime-venv" / "pyvenv.cfg").touch()
    projects, _ = find_project_folders(repository)
    assert projects == [repository / "FlightDeployment", repository / "SimDeployment"]


def test_find_project_folders_does_not_look_inside_a_project(repository):
    """Projects nested inside a project folder belong to it and are not found"""
    make_project(repository / "SimDeployment" / "Nested")
    make_project(repository / "group" / "Deeper" / "Third")
    projects, _ = find_project_folders(repository)
    assert projects == [
        repository / "FlightDeployment",
        repository / "SimDeployment",
        repository / "group" / "Deeper" / "Third",
    ]


def test_find_project_folders_at_a_project(repository):
    """Scanning a project folder, or a framework checkout, finds that one project"""
    assert find_project_folders(repository / "SimDeployment")[0] == [
        repository / "SimDeployment"
    ]
    assert find_project_folders(repository / "lib" / "fprime")[0] == [
        repository / "lib" / "fprime"
    ]


def test_find_project_folders_survives_broken_settings(repository):
    """A settings.ini naming a missing path does not stop the scan: the folder is kept, its build reports it"""
    make_project(repository / "Broken", "[fprime]\nframework_path: ../missing\n")
    projects, _ = find_project_folders(repository)
    assert projects == [
        repository / "Broken",
        repository / "FlightDeployment",
        repository / "SimDeployment",
    ]


def test_find_project_folders_none(tmp_path):
    """A directory without project folders yields nothing"""
    (tmp_path / "docs").mkdir()
    assert find_project_folders(tmp_path) == ([], [])


@pytest.mark.parametrize(
    "args, expected",
    [
        (["build", "--each-project"], ["build"]),
        (
            ["build", "--each-project", "-j", "4", "--all"],
            ["build", "-j", "4", "--all"],
        ),
        (
            ["generate", "--each", "aarch64-linux", "-DX=Y"],
            ["generate", "aarch64-linux", "-DX=Y"],
        ),
        (
            ["check", "--each-project", "--pass-through", "--each-project"],
            ["check", "--pass-through", "--each-project"],
        ),
    ],
)
def test_strip_each_project_flag(args, expected):
    """Only the --each-project flag is removed from the arguments given to each folder"""
    assert strip_each_project_flag(args) == expected


def test_each_project_runs_every_folder(repository, runs, monkeypatch, capsys):
    """One separate run per project folder, in that folder, with the remaining arguments"""
    monkeypatch.chdir(repository)
    status = utility_entry(["build", "--each-project", "-j", "3", "--preset", "sim"])
    assert status == 0
    expected = [
        sys.executable,
        "-m",
        "fprime.util",
        "build",
        "-j",
        "3",
        "--preset",
        "sim",
    ]
    assert runs["calls"] == [
        (expected, repository / "FlightDeployment"),
        (expected, repository / "SimDeployment"),
    ]
    output = capsys.readouterr().out
    assert "PASSED  FlightDeployment" in output
    assert "PASSED  SimDeployment" in output


@pytest.mark.parametrize("command", ["generate", "build", "check", "purge"])
def test_each_project_commands(repository, runs, monkeypatch, command):
    """generate, build, check and purge may be run in every project folder"""
    monkeypatch.chdir(repository)
    assert utility_entry([command, "--each-project"]) == 0
    assert [call[0][3:] for call in runs["calls"]] == [[command], [command]]


def test_each_project_failure_is_reported_and_does_not_stop(
    repository, runs, monkeypatch, capsys
):
    """A failing folder is named, the remaining folders still run, and the exit code is non-zero"""
    monkeypatch.chdir(repository)
    runs["fail"].add("FlightDeployment")
    status = utility_entry(["build", "--each-project"])
    assert status == 1
    assert [call[1].name for call in runs["calls"]] == [
        "FlightDeployment",
        "SimDeployment",
    ]
    captured = capsys.readouterr()
    assert "failed in project folder: FlightDeployment (exit code 2)" in captured.err
    assert "failed in 1 of 2 project folder(s): FlightDeployment" in captured.err
    assert "FAILED  FlightDeployment" in captured.out
    assert "PASSED  SimDeployment" in captured.out


def test_each_project_without_project_folders(tmp_path, runs, monkeypatch, capsys):
    """No project folders is an error, not a silent success"""
    monkeypatch.chdir(tmp_path)
    assert utility_entry(["build", "--each-project"]) == 1
    assert runs["calls"] == []
    assert "No project folders found" in capsys.readouterr().err


def test_each_project_from_a_subdirectory_only_scans_below(
    repository, runs, monkeypatch
):
    """The scan only looks down from the working directory"""
    monkeypatch.chdir(repository / "MyProject")
    assert utility_entry(["build", "--each-project"]) == 1
    assert runs["calls"] == []


@pytest.mark.parametrize(
    "extra",
    [["-r", "SimDeployment"], ["-p", "SimDeployment"], ["--build-cache", "cache"]],
)
def test_each_project_rejects_single_project_selectors(
    repository, runs, monkeypatch, capsys, extra
):
    """--each-project cannot be combined with the flags selecting one project, directory or build cache"""
    monkeypatch.chdir(repository)
    with pytest.raises(SystemExit) as exit_info:
        parse_args(["build", "--each-project", *extra])
    assert exit_info.value.code == 1
    assert "cannot be used with" in capsys.readouterr().out
    assert runs["calls"] == []


@pytest.mark.parametrize("command", ["info", "new", "format", "impl", "hash-to-file"])
def test_each_project_only_on_supported_commands(command, capsys):
    """Commands that are not run per project folder do not take the flag"""
    with pytest.raises(SystemExit):
        parse_args([command, "--each-project"])


def test_without_flag_root_still_fails_with_hint(repository, runs, monkeypatch, capsys):
    """Without the flag nothing changes at the repository root, other than a hint naming the flag"""
    monkeypatch.chdir(repository)
    parsed, _, _, _, _ = parse_args(["build"])
    assert parsed.each_project is False
    assert utility_entry(["build"]) == 1
    output = capsys.readouterr().out
    assert "Could not detect project directory" in output
    assert "--each-project" in output
    assert runs["calls"] == []


def test_all_and_root_are_unchanged(repository):
    """--all keeps its meaning (a build target flag) and -r/--root still selects one project"""
    parsed, _, _, _, _ = parse_args(
        ["build", "--all", "-r", str(repository / "SimDeployment")]
    )
    assert parsed.all is True
    assert parsed.each_project is False
    assert parsed.root == str(repository / "SimDeployment")
    assert Build.find_nearest_parent_project(repository / "SimDeployment") == (
        repository / "SimDeployment"
    )


def test_each_project_runs_real_processes(repository, monkeypatch, capfd):
    """Without mocks: each folder gets its own fprime-util process and a real failure is collected"""
    monkeypatch.chdir(repository)
    # No build cache was generated, so the build fails in both folders, each naming its own build cache
    status = utility_entry(["build", "--each-project"])
    assert status == 1
    captured = capfd.readouterr()
    assert (
        str(repository / "FlightDeployment" / "build-fprime-automatic-aarch64-linux")
        in captured.err
    )
    assert (
        str(repository / "SimDeployment" / "build-fprime-automatic-native")
        in captured.err
    )
    assert (
        "failed in 2 of 2 project folder(s): FlightDeployment, SimDeployment"
        in captured.err
    )
