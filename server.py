import os, hashlib, logging
from pathlib import Path
from urllib.parse import unquote, quote
from contextlib import asynccontextmanager
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import StreamingResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
import aiofiles, uvicorn

logger = logging.getLogger("server")
STORAGE = Path("server_storage")
CHUNK = 512 * 1024
STORAGE.mkdir(exist_ok=True)

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(f"Сервер запущен: {STORAGE.absolute()}")
    for f in STORAGE.glob("*.tmp"):
        try: f.unlink()
        except: pass
    yield

app = FastAPI(title="Файловый обмен", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

def decode(name: str) -> str:
    d = name
    while d != (prev := d): d = unquote(prev)
    return os.path.basename(d.replace('\\', '/'))[:255]

def safe_path(name: str) -> Path:
    f = (STORAGE / decode(name)).resolve()
    if not str(f).startswith(str(STORAGE.resolve())): raise HTTPException(403)
    return f

@app.post("/upload")
async def upload(file: UploadFile = File(...)):
    if not file.filename: raise HTTPException(400)
    name = decode(file.filename)
    tmp = STORAGE / (name + ".tmp")
    try:
        sha, size = hashlib.sha256(), 0
        async with aiofiles.open(tmp, "wb") as f:
            while ch := await file.read(CHUNK):
                await f.write(ch); sha.update(ch); size += len(ch)
        cs = sha.hexdigest()
        dst = STORAGE / name
        if dst.exists(): dst.unlink()
        tmp.rename(dst)
        async with aiofiles.open(dst.with_suffix(dst.suffix + ".checksum"), "w") as f:
            await f.write(cs)
        return {"status": "ok", "filename": name, "size": size, "checksum": cs}
    except:
        if tmp.exists(): tmp.unlink()
        raise HTTPException(500)

@app.get("/download/{name:path}")
async def download(name: str):
    path = safe_path(name)
    if not path.exists(): raise HTTPException(404)
    sz = path.stat().st_size
    async def stream():
        async with aiofiles.open(path, "rb") as f:
            while ch := await f.read(CHUNK): yield ch
    r = StreamingResponse(stream(), media_type="application/octet-stream")
    r.headers["Content-Length"] = str(sz)
    r.headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote(path.name)}"
    return r

@app.head("/download/{name:path}")
async def head_download(name: str):
    path = safe_path(name)
    if not path.exists(): raise HTTPException(404)
    return JSONResponse({}, headers={"Content-Length": str(path.stat().st_size)})

@app.get("/checksum/{name:path}")
async def checksum(name: str):
    path = safe_path(name)
    if not path.exists(): raise HTTPException(404)
    cs_path = path.with_suffix(path.suffix + ".checksum")
    if cs_path.exists():
        async with aiofiles.open(cs_path) as f: return {"checksum": (await f.read()).strip()}
    sha = hashlib.sha256()
    async with aiofiles.open(path, "rb") as f:
        while ch := await f.read(CHUNK): sha.update(ch)
    return {"checksum": sha.hexdigest()}

@app.get("/list")
async def list_files():
    files = []
    for p in STORAGE.iterdir():
        if not p.is_file() or p.suffix in ('.checksum', '.tmp'): continue
        cs_path = p.with_suffix(p.suffix + ".checksum")
        cs = None
        if cs_path.exists():
            async with aiofiles.open(cs_path) as f: cs = (await f.read()).strip()
        files.append({"name": p.name, "size": p.stat().st_size, "modified": p.stat().st_mtime, "checksum": cs})
    return sorted(files, key=lambda x: x["name"])

@app.delete("/delete/{name:path}")
async def delete(name: str):
    path = safe_path(name)
    if not path.exists(): raise HTTPException(404)
    path.unlink()
    cs = path.with_suffix(path.suffix + ".checksum")
    if cs.exists(): cs.unlink()
    return {"status": "deleted"}

@app.get("/health")
async def health():
    files = [f for f in STORAGE.iterdir() if f.is_file() and f.suffix not in ('.checksum', '.tmp')]
    size = sum(f.stat().st_size for f in files)
    return {"status": "ok", "storage_size_mb": round(size/1024/1024, 2), "files_count": len(files)}

def run(host="0.0.0.0", port=8080):
    uvicorn.run("server:app", host=host, port=port, log_level="info", timeout_keep_alive=30)

if __name__ == "__main__":
    run()