import base64, pathlib, runpy, sys
parts = []
for i in range(3):
    p = pathlib.Path(f"main.b64.part{i}")
    if not p.exists():
        raise SystemExit(f"missing {p}")
    parts.append(p.read_text().strip())
data = base64.b64decode("".join(parts))
pathlib.Path("_main_rebuilt.py").write_bytes(data)
sys.argv[0] = "_main_rebuilt.py"
runpy.run_path("_main_rebuilt.py", run_name="__main__")
