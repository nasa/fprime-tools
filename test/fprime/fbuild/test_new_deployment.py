"""
(test) fprime.util.cookiecutter_wrapper - new_deployment():
Test adding a new deployment to a project using cookiecutter.

This test verifies the behavior of creating deployments in non-root directories,
specifically testing the automatic detection and adjustment of include paths.
"""

import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from fprime.fbuild.builder import Build
from fprime.util.cookiecutter_wrapper import new_deployment


class TestNewDeployment(unittest.TestCase):
    """Test the new_deployment function"""

    def setUp(self):
        """Set up a temporary directory structure for testing"""
        # Create a temporary directory to simulate a project
        self.temp_dir = tempfile.mkdtemp()
        self.project_root = Path(self.temp_dir) / "project_root"
        self.project_root.mkdir()

        # Create a subdirectory to simulate a Deployments directory
        self.deployments_dir = self.project_root / "Deployments"
        self.deployments_dir.mkdir()

        # Create a CMakeLists.txt file in the project root
        with open(self.project_root / "CMakeLists.txt", "w") as f:
            f.write("# Project CMakeLists.txt\n")

        # Create a settings.ini file in the project root
        with open(self.project_root / "settings.ini", "w") as f:
            f.write("[fprime]\n")
            f.write("project_root = .\n")
            f.write(f"framework_path = {self.project_root}\n")

        # Save the original working directory
        self.original_cwd = os.getcwd()

    def tearDown(self):
        """Clean up temporary directory"""
        # Change back to the original working directory
        os.chdir(self.original_cwd)

        # Remove the temporary directory
        shutil.rmtree(self.temp_dir)

    @patch("fprime.util.cookiecutter_wrapper.cookiecutter")
    @patch("fprime.util.cookiecutter_wrapper.register_with_cmake")
    def test_new_deployment_in_root_dir(self, mock_register, mock_cookiecutter):
        """Test creating a deployment in the project root directory"""
        # Change to the project root directory
        os.chdir(self.project_root)

        # Mock the build object
        mock_build = MagicMock(spec=Build)
        mock_build.get_settings.return_value = self.project_root
        mock_build.cmake_root = self.project_root

        # Mock the parsed arguments
        mock_args = MagicMock()
        mock_args.force = False
        mock_args.overwrite = False

        # Mock the cookiecutter function to return a path
        mock_cookiecutter.return_value = str(self.project_root / "MyDeployment")

        # Call the function
        result = new_deployment(mock_build, mock_args)

        # Verify the result
        self.assertEqual(result, 0)

        # Verify that cookiecutter was called with the correct arguments
        mock_cookiecutter.assert_called_once()
        args, kwargs = mock_cookiecutter.call_args
        self.assertIn("extra_context", kwargs)
        self.assertEqual(kwargs["extra_context"], {})  # No include path prefix

    @patch("fprime.util.cookiecutter_wrapper.cookiecutter")
    @patch("fprime.util.cookiecutter_wrapper.register_with_cmake")
    def test_new_deployment_in_subdir(self, mock_register, mock_cookiecutter):
        """Test creating a deployment in a subdirectory"""
        # Change to the Deployments directory
        os.chdir(self.deployments_dir)

        # Mock the build object
        mock_build = MagicMock(spec=Build)
        mock_build.get_settings.return_value = self.project_root
        mock_build.cmake_root = self.project_root

        # Mock the parsed arguments
        mock_args = MagicMock()
        mock_args.force = False
        mock_args.overwrite = False

        # Mock the cookiecutter function to return a path
        mock_cookiecutter.return_value = str(self.deployments_dir / "MyDeployment")

        # Call the function
        result = new_deployment(mock_build, mock_args)

        # Verify the result
        self.assertEqual(result, 0)

        # Verify that cookiecutter was called with the correct arguments
        mock_cookiecutter.assert_called_once()
        args, kwargs = mock_cookiecutter.call_args
        self.assertIn("extra_context", kwargs)
        self.assertIn("__include_path_prefix", kwargs["extra_context"])
        self.assertEqual(
            kwargs["extra_context"]["__include_path_prefix"], "Deployments/"
        )
        self.assertEqual(kwargs["extra_context"]["deployment_namespace"], "Deployments")

    def create_deployment(self, name, phased=False, overwrite=False):
        """Create a deployment from the builtin template, accepting defaults, and return its instances.fpp module"""
        os.chdir(self.deployments_dir)
        mock_build = MagicMock(spec=Build)
        mock_build.get_settings.side_effect = lambda key, default: (
            self.project_root if key == "project_root" else default
        )
        mock_build.cmake_root = self.project_root
        mock_args = MagicMock(force=False, overwrite=overwrite, phased=phased)

        def answer(var_name, default, *_):
            return name if var_name == "deployment_name" else default

        with (
            patch("cookiecutter.prompt.read_user_variable", side_effect=answer),
            patch(
                "cookiecutter.prompt.read_user_choice",
                side_effect=lambda _, options, *__: options[0],
            ),
            patch("fprime.util.cookiecutter_wrapper.register_with_cmake"),
        ):
            self.assertEqual(new_deployment(mock_build, mock_args), 0)
        text = (self.deployments_dir / name / "Top" / "instances.fpp").read_text()
        return re.search(r"^module (\S+) \{", text, re.MULTILINE).group(1)

    def test_deployments_in_one_directory_get_distinct_namespaces(self):
        """Test only the first deployment in a directory defaults to the directory's namespace"""
        for phased in (False, True):
            with self.subTest(phased=phased):
                prefix = "Phased" if phased else "Plain"
                self.deployments_dir = self.project_root / f"{prefix}Deployments"
                self.deployments_dir.mkdir()
                namespaces = [
                    self.create_deployment(name, phased=phased)
                    for name in ("First", "Second", "Third")
                ]
                self.assertEqual(
                    namespaces, [f"{prefix}Deployments", "Second", "Third"]
                )

    def test_overwrite_keeps_default_namespaces(self):
        """Test regenerating deployments with --overwrite keeps the namespace each was created with"""
        for overwrite in (False, True):
            self.assertEqual(
                self.create_deployment("First", overwrite=overwrite), "Deployments"
            )
            self.assertEqual(
                self.create_deployment("Second", overwrite=overwrite), "Second"
            )

    def test_similar_namespace_is_not_in_use(self):
        """Test a sibling whose namespace only starts with the directory name does not change the default"""
        top_dir = self.deployments_dir / "Existing" / "Top"
        top_dir.mkdir(parents=True)
        (top_dir / "instances.fpp").write_text("module DeploymentsOther {\n}\n")
        self.assertEqual(self.create_deployment("First"), "Deployments")


if __name__ == "__main__":
    unittest.main()
