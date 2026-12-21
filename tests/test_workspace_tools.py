import subprocess
import tempfile
import unittest
from pathlib import Path

from tool_runtime import ToolPermissionError, ToolRegistry, ToolRuntime
from workspace_tools import register_workspace_tools


class WorkspaceToolsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "hello.txt").write_text("CYBER_IA2 workspace\nsecond line\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        self.registry = ToolRegistry()
        register_workspace_tools(self.registry, self.root, {"builder"})
        self.runtime = ToolRuntime(self.registry)

    def tearDown(self):
        self.temp.cleanup()

    def test_list_and_read_workspace_files(self):
        listing = self.runtime.invoke("builder", "workspace.list_files", {})
        self.assertIn("hello.txt", [x["name"] for x in listing["entries"]])
        result = self.runtime.invoke("builder", "workspace.read_text", {"path": "hello.txt"})
        self.assertIn("CYBER_IA2", result["content"])

    def test_search_text(self):
        result = self.runtime.invoke("builder", "workspace.search_text", {"query": "second"})
        self.assertEqual(result["matches"][0]["line"], 2)

    def test_rejects_path_traversal(self):
        with self.assertRaises(Exception):
            self.runtime.invoke("builder", "workspace.read_text", {"path": "../outside.txt"})

    def test_rejects_file_symlinks_inside_workspace(self):
        outside = Path(self.temp.name) / "outside.txt"
        outside.write_text("must not be read", encoding="utf-8")
        link = self.root / "linked.txt"
        link.symlink_to(outside)
        with self.assertRaises(Exception):
            self.runtime.invoke("builder", "workspace.read_text", {"path": "linked.txt"})

    def test_rejects_symlinked_directory_components(self):
        outside = Path(self.temp.name) / "outside-dir"
        outside.mkdir()
        (outside / "secret.txt").write_text("must not be read", encoding="utf-8")
        (self.root / "linked-dir").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(Exception):
            self.runtime.invoke(
                "builder", "workspace.read_text", {"path": "linked-dir/secret.txt"}
            )

    def test_git_tools_are_read_only(self):
        status = self.runtime.invoke("builder", "git.status", {})
        self.assertIsInstance(status["status"], str)
        self.assertNotIn("git.commit", [x["name"] for x in self.registry.discover("builder")])

    def test_all_tool_schemas_have_object_properties(self):
        for tool in self.registry.discover("builder"):
            schema = tool["input_schema"]
            self.assertEqual(schema.get("type"), "object")
            self.assertIsInstance(schema.get("properties"), dict, tool["name"])

    def test_tools_are_agent_scoped(self):
        with self.assertRaises(ToolPermissionError):
            self.runtime.invoke("other-agent", "workspace.list_files", {})


if __name__ == "__main__":
    unittest.main()
