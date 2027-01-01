"""fprime.fbuild.cli: fbuild command line processing

Command line processing functions for fbuild (fprime build system targets) of "generate", "purge", and build system
target operations.

@author mstarch
"""

import argparse
from pathlib import Path
from typing import Callable, Dict, List, Tuple

from fprime.common.utils import confirm
from fprime.fbuild.builder import Build
from fprime.fbuild.enumerator import DesignateTargetAction
from fprime.fbuild.target import Target
from fprime.fbuild.types import BuildType


EACH_PROJECT_HELP = (
    "Run this command in every project folder found below the working directory, one separate run per "
    "folder. A project folder holds a settings.ini and a CMakeLists.txt that calls project(). "
    "The framework and libraries are not project folders."
)


def get_target(parsed: argparse.Namespace) -> Target:
    """Gets the target given the argparse namespace

    Takes the parsed namespace and processes it to a known matching target.

    Args:
        parsed: argparse namespace to read values from

    Returns:
        target that can support the given supplied namespace
    """
    mnemonic = parsed.command
    flags = {
        flag for flag in Target.get_all_possible_flags() if getattr(parsed, flag, False)
    }
    return Target.get_target(mnemonic, flags)


def run_fbuild_cli(
    build: Build,
    parsed: argparse.Namespace,
    cmake_args: Dict[str, str],
    make_args: Dict[str, str],
    pass_through: List[str],
):
    """Execution of the fbuild commands

    Args:
        build: build object, pre-loaded, iff not "generate" or "purged"
        parsed: parsed arguments object.
        cmake_args: cmake commands from parsed output
        make_args: arguments to supply to the build tool (make or ninja)
    """
    if parsed.command == "generate":
        if parsed.force and build.build_dir.exists():
            print(f"[INFO] Purging build directory at: {build.build_dir}")
            build.purge()

        toolchain = build.find_toolchain()
        print(f"[INFO] Generating build directory at: {build.build_dir}")
        print(f"[INFO] Using toolchain file {toolchain} for platform {parsed.platform}")
        if parsed.disable_sanitizers:
            # The following options are defined in F' to have CMake enable the sanitizers
            cmake_args["ENABLE_SANITIZER_LEAK"] = "OFF"
            cmake_args["ENABLE_SANITIZER_ADDRESS"] = "OFF"
            cmake_args["ENABLE_SANITIZER_UNDEFINED_BEHAVIOR"] = "OFF"
        if toolchain is not None:
            cmake_args["CMAKE_TOOLCHAIN_FILE"] = toolchain

        if parsed.make:
            # No need to change CMAKE_GENERATOR since the default is Unix Makefiles
            pass
        else:
            # Sets Ninja as the default build system
            cmake_args["CMAKE_GENERATOR"] = "Ninja"

        preset = build.get_settings("preset", "") or None

        if preset:
            print(f"[INFO] Using CMake preset '{preset}'")

        build.generate(cmake_args, preset=preset)
    elif parsed.command == "purge":
        # Since purge does not load its "base", we need to overload the platform
        purge(build, parsed)

    else:
        target = get_target(parsed)
        option_args = {
            flag: getattr(parsed, flag.lstrip("-").replace("-", "_"), False)
            for flag, _ in target.option_args()
        }
        target.execute(
            build,
            Path(parsed.path),
            args=(make_args, pass_through, option_args),
        )


def purge(build: Build, parsed: argparse.Namespace):
    for purge_build in Build.get_build_list(
        build,
        parsed.build_cache,
        ignore_invalid=parsed.force,
        preset=getattr(parsed, "preset", None),
    ):
        print(
            f"[INFO] {parsed.command.title()} build directory at: {purge_build.build_dir}"
        )
        try:
            perform_purge = False
            if parsed.force:
                if Path(purge_build.build_dir).is_dir():
                    perform_purge = True
                else:
                    print(
                        f"[INFO] Skipping purge. The following directory does not exist: {purge_build.build_dir}"
                    )
            else:
                perform_purge = confirm("Purge this directory?")

            if perform_purge:
                purge_build.purge()

            install_dir = purge_build.install_dest_exists()
            if (
                purge_build.build_type != BuildType.BUILD_CUSTOM
                and install_dir
                and install_dir.exists()
            ):
                print(
                    f"[INFO] {parsed.command.title()} install directory at: {install_dir}"
                )
                if parsed.force or confirm(
                    f"Purge installation directory at {install_dir} ?"
                ):
                    purge_build.purge_install()
        except PermissionError as e:
            print(
                f"Error: Permission denied while purging {purge_build.build_dir}: {e}"
            )


def add_target_parser(
    target: Target,
    subparsers,
    common: argparse.ArgumentParser,
    existing: Dict[str, Tuple[argparse.ArgumentParser, List[str]]],
    help_text: "HelpText",
) -> str:
    """Add a subparser for a given build target

    For a given build target, construct an argument parser with mnemonic as subcommand and needed flags. Then add it as
    a subparser to the global parent. If it already exists in existing, then just add non-existent flags/

    Args:
        target:     target for building a new subparser
        subparsers: argument parser to add a subparser to
        common:     common subparser to be used as parent carrying common flags
        existing:   dictionary storing the mnemonic to parser and flags tuple
        help_text:  mnemonic to help text mapping

    Returns:
        Name of the command this parser handles

    Notes:
        This functions has side effects of editing existing and the list of subparsers
    """
    help_string = help_text.short(
        target.mnemonic, f"{target.desc} in the specified directory"
    )
    description = help_text.long(target.mnemonic, help_string)
    if target.mnemonic not in existing:
        parser = subparsers.add_parser(
            target.mnemonic,
            parents=[common],
            add_help=False,
            description=description,
            help=help_string,
            formatter_class=argparse.RawDescriptionHelpFormatter,
        )
        # --ut flag also exists at the global parsers, skip adding it
        existing[target.mnemonic] = (parser, ["ut"])
        # Common target-only items
        parser.add_argument(
            "-j",
            "--jobs",
            type=int,
            help="Parallel build job count. Default: build tool default (make: 1, ninja: # of cores)",
        )
        if target.mnemonic in ["build", "check"]:
            parser.add_argument(
                "--each-project",
                action="store_true",
                default=False,
                help=EACH_PROJECT_HELP,
            )
    parser, flags = existing[target.mnemonic]
    new_flags = [flag for flag in target.flags if flag not in flags]
    for flag in new_flags:
        extra_help = (
            f". Use '--pass-through' to supply '{target.pass_handler()}' arguments"
            if target.allows_pass_args()
            else ""
        )
        # Target flag special handling
        if flag == "target":
            parser.add_argument(
                f"--target",
                type=str,
                action=DesignateTargetAction,
                default=None,
                nargs=1,
                help=f"{target.desc}",
            )
        else:
            parser.add_argument(
                f"--{flag}",
                action="store_true",
                default=False,
                help=f"{target.desc}{extra_help}",
            )
    for flag, description in filter(
        lambda flag_desc: flag_desc[0] not in flags, target.option_args()
    ):
        parser.add_argument(flag, action="store_true", help=f"{description}")
        new_flags.append(flag)
    # Allow pass through arguments
    if target.pass_handler() and "--pass-through" not in flags:
        parser.add_argument(
            "--pass-through",
            nargs=argparse.REMAINDER,
            default=[],
            help="If specified, --pass-through must be the last argument. Remaining arguments passed to underlying executable",
        )
        flags.append("--pass-through")
    flags.extend(new_flags)
    return target.mnemonic


def add_special_targets(
    subparsers, common: argparse.ArgumentParser, help_text: "HelpText"
) -> List[str]:
    """Add in generate and purge commands

    Args:
        subparsers: subparsers used to create new subparsers
        common: common parser
        help_text: map of mnemonic to help text

    Returns:
        ["generate", "purge"] list of special targets
    """

    generate_parser = subparsers.add_parser(
        "generate",
        help=help_text.short(
            "generate", "Generate a build cache for specified project"
        ),
        description=help_text.long(
            "generate", "Generate a build cache for specified project"
        ),
        parents=[common],
        add_help=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    generate_parser.add_argument(
        "--disable-sanitizers",
        default=False,
        help="Disable the compiler sanitizers. Sanitizers are only enabled by default when --ut is provided.",
        action="store_true",
    )
    generate_parser.add_argument(
        "--make",
        action="store_true",
        help="Use the Unix Makefiles build system instead of Ninja",
    )
    # The following option is specified only to show up in --help.
    # It is not handled by argparse, but in fprime.util.cli:validate()
    generate_parser.add_argument(
        "-D<VAR>[:<TYPE>]=<VALUE>",
        action="store_true",
        help="Pass -D flags through to CMake. Can be used multiple times.",
    )
    generate_parser.add_argument(
        "-f",
        "--force",
        default=False,
        action="store_true",
        help="Before generating, purges the build directory by force if it already exists. No confirmation will be requested.",
    )
    purge_parser = subparsers.add_parser(
        "purge",
        help=help_text.short("purge", "Remove build caches for specified project"),
        description=help_text.long(
            "purge", "Remove build caches for specified project"
        ),
        add_help=False,
        parents=[common],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    for each_parser in [generate_parser, purge_parser]:
        each_parser.add_argument(
            "--each-project",
            action="store_true",
            default=False,
            help=EACH_PROJECT_HELP,
        )
    purge_parser.add_argument(
        "-f",
        "--force",
        default=False,
        action="store_true",
        help="Purges the build directory by force. No confirmation will be requested.",
    )
    return ["generate", "purge"]


def add_fbuild_parsers(
    subparsers, common: argparse.ArgumentParser, help_text: "HelpText"
) -> Tuple[Dict[str, Callable], Dict[str, argparse.ArgumentParser]]:
    """Add in the build-system targets: generate, purge, and all build endpoints

    Sets up the targets used to generate and run the build system. This includes the purge command for cleaning up. This
    wraps up all targets defined in the targets list in fprime.fbuild.builder

    Args:
        subparsers: subparsers object used to add subparsers to the global CLI
        common: common parser used to add all common arguments
        help_text: map of mnemonics to help text

    Returns:
        Tuple of two dictionaries mapping command name to the function used to process commands and to parser
    """
    parsers = {}
    run_map = {
        add_target_parser(
            target, subparsers, common, parsers, help_text=help_text
        ): run_fbuild_cli
        for target in Target.get_all_targets()
    }
    run_map.update(
        {
            command: run_fbuild_cli
            for command in add_special_targets(subparsers, common, help_text=help_text)
        }
    )
    return run_map, parsers
