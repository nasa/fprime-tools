"""
(test) fprime.util.build_helper:

Tests that the command line arguments reach the build loaded for a command.
"""

from pathlib import Path

import pytest

from fprime.fbuild.builder import Build
from fprime.util.build_helper import load_build
from fprime.util.cli import (
    parse_args,
    skip_build_cache_validation,
    utility_entry,
)


@pytest.fixture
def project(tmp_path) -> Path:
    """A minimal project with plain and "sim" preset build caches for both build types"""
    framework = tmp_path / "fprime"
    (framework / "cmake").mkdir(parents=True)
    (framework / "cmake" / "FPrime.cmake").touch()
    (tmp_path / "CMakeLists.txt").write_text("project(TestProject)\n")
    (tmp_path / "settings.ini").write_text(f"[fprime]\nframework_path = {framework}\n")
    for name in ["native", "native-ut", "native-sim", "native-sim-ut"]:
        cache = tmp_path / f"build-fprime-automatic-{name}"
        cache.mkdir()
        (cache / ".fprime-build-dir").touch()
    return tmp_path


def _load(project: Path, *args: str) -> Build:
    """Parse the arguments and load the build as utility_entry does"""
    parsed, _, _, _, _ = parse_args([*args, "-r", str(project)])
    return load_build(parsed, skip_build_cache_validation(parsed))


@pytest.mark.parametrize(
    "args, expected",
    [
        (["build"], "native"),
        (["build", "--preset", "sim"], "native-sim"),
        (["build", "--ut", "--preset", "sim"], "native-sim-ut"),
        (["check", "--preset", "sim"], "native-sim-ut"),
        (["purge", "--preset", "sim"], "native-sim"),
        (["info", "--preset", "sim"], "native-sim"),
        (["hash-to-file", "0x10", "--preset", "sim"], "native-sim"),
    ],
)
def test_preset_selects_build_cache(project, args, expected):
    """--preset on the command line selects the preset build cache for every command, not only generate"""
    build = _load(project, *args)
    assert build.build_dir == project / f"build-fprime-automatic-{expected}"


def test_preset_generate_and_load_agree(project):
    """generate --preset and build --preset must use the same build cache"""
    generated = _load(project, "generate", "--force", "--preset", "sim")
    loaded = _load(project, "build", "--preset", "sim")
    assert generated.build_dir == loaded.build_dir


def test_settings_ini_preset_still_loads(project):
    """A preset from settings.ini keeps working without --preset, and --preset overrides it"""
    with open(project / "settings.ini", "a") as settings:
        settings.write("preset: ini-preset\n")
    (project / "build-fprime-automatic-native-ini-preset").mkdir()
    (project / "build-fprime-automatic-native-ini-preset" / ".fprime-build-dir").touch()

    assert _load(project, "build").build_dir.name.endswith("native-ini-preset")
    assert _load(project, "build", "--preset", "sim").build_dir.name.endswith(
        "native-sim"
    )


def test_missing_preset_cache_is_an_error(project, capsys):
    """A preset without a build cache fails naming the preset build cache"""
    status = utility_entry(["build", "--preset", "other", "-r", str(project)])
    assert status == 1
    assert "build-fprime-automatic-native-other" in capsys.readouterr().err


def test_purge_preset_only_purges_preset_caches(project):
    """purge --preset removes the preset build caches and leaves the others"""
    status = utility_entry(["purge", "--force", "--preset", "sim", "-r", str(project)])
    assert status in (0, None)
    remaining = sorted(path.name for path in project.glob("build-fprime-automatic-*"))
    assert remaining == [
        "build-fprime-automatic-native",
        "build-fprime-automatic-native-ut",
    ]
