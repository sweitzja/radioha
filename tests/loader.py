"""Load the pure-Python parts of the integration without Home Assistant."""
import importlib.util, pathlib, sys, types

root = pathlib.Path(__file__).resolve().parents[1] / "custom_components" / "radioha"
pkg = types.ModuleType("radioha"); pkg.__path__ = [str(root)]; sys.modules["radioha"] = pkg
for name in ("decoder", "wirelesstag", "tracker"):
    spec = importlib.util.spec_from_file_location(f"radioha.{name}", root / f"{name}.py")
    mod = importlib.util.module_from_spec(spec); sys.modules[f"radioha.{name}"] = mod; spec.loader.exec_module(mod)
