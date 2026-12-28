import base64, pathlib, runpy, sys
parts = [pathlib.Path(f"main.b64.part{i}").read_text().strip() for i in range(10)]
data = base64.b64decode("".join(parts))
pathlib.Path("_main_rebuilt.py").write_bytes(data)
sys.argv[0] = "_main_rebuilt.py"
runpy.run_path("_main_rebuilt.py", run_name="__main__")
