import base64, pathlib, zlib, runpy, sys
b64 = "".join(pathlib.Path(f"main.zlib.part{i}").read_text().strip() for i in range(4))
data = zlib.decompress(base64.b64decode(b64))
pathlib.Path("_main_rebuilt.py").write_bytes(data)
sys.argv[0] = "_main_rebuilt.py"
runpy.run_path("_main_rebuilt.py", run_name="__main__")
