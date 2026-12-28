"""Every name a factory module imports from the package is still that module when the module has loaded: nothing
defined later in the file (a function, a constant) has taken its name. A request door function named `kept` once
hid the module `kept`, and only the paths no test took (the cache, with no --keep) failed."""
import ast
import importlib
import pathlib
import types
import unittest

PACKAGE = pathlib.Path(__file__).resolve().parent.parent / "factory"


class ImportedNamesStayModules(unittest.TestCase):
    def test_no_module_imported_from_the_package_is_shadowed(self):
        checked = 0
        for path in sorted(PACKAGE.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            names = [a.asname or a.name for node in tree.body if isinstance(node, ast.ImportFrom) and node.level == 1 and not node.module
                     for a in node.names if (PACKAGE / f"{a.name}.py").exists() or (PACKAGE / a.name / "__init__.py").exists()]
            if not names:
                continue
            module = importlib.import_module(f"factory.{path.stem}")
            for name in names:
                with self.subTest(module=path.stem, name=name):
                    self.assertIsInstance(getattr(module, name), types.ModuleType)
                    checked += 1
        self.assertGreater(checked, 20)


if __name__ == "__main__":
    unittest.main()
