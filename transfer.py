import aiohttp, aiofiles, hashlib, asyncio, logging, time
from typing import Optional, Callable, Dict, List
from pathlib import Path
from urllib.parse import quote, unquote

logger = logging.getLogger("transfer")

CHUNK_SIZE = 512 * 1024
CONNECT_TIMEOUT = 10
SOCK_READ_TIMEOUT = 60
MIN_SPEED = 1024 * 50

class TransferError(Exception): pass
class ConnectionError(TransferError): pass
class ChecksumError(TransferError): pass
class TimeoutError(TransferError): pass

class FileTransfer:
    def __init__(self, server_url="http://localhost:8080"):
        self.server_url = server_url.rstrip('/')
        self.session = None
        self.lock = asyncio.Lock()
        self.last_speed = 0
    
    async def _session(self):
        async with self.lock:
            if not self.session or self.session.closed:
                self.session = aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=None, connect=CONNECT_TIMEOUT, sock_read=SOCK_READ_TIMEOUT),
                    connector=aiohttp.TCPConnector(limit=10, force_close=True)
                )
            return self.session
    
    async def close(self):
        async with self.lock:
            if self.session and not self.session.closed:
                await self.session.close()
    
    def _encode(self, name: str) -> str:
        d = name
        while d != (prev := d): d = unquote(prev)
        return '/'.join(quote(p, safe='') for p in d.split('/'))
    
    def _timeout(self, size: int) -> int:
        speed = max(self.last_speed * 0.5 if self.last_speed else 0, MIN_SPEED)
        return min(int(size / speed * 1.1) + 60, 86400)
    
    async def available(self) -> bool:
        try:
            s = await self._session()
            async with s.get(f"{self.server_url}/health", timeout=aiohttp.ClientTimeout(total=3)) as r:
                return r.status == 200
        except: return False
    
    async def upload(self, path: str, progress: Callable = None, retries=2) -> Dict:
        path = Path(path)
        if not path.exists(): raise FileNotFoundError(path)
        
        name, size = path.name, path.stat().st_size
        timeout = self._timeout(size)
        
        async def sender():
            nonlocal sent, cancelled
            try:
                async with aiofiles.open(path, 'rb') as f:
                    while ch := await f.read(CHUNK_SIZE):
                        if cancelled: break
                        sha.update(ch); sent += len(ch)
                        if progress:
                            await asyncio.get_event_loop().run_in_executor(None, progress, sent, size)
                        yield ch; await asyncio.sleep(0)
            except GeneratorExit: cancelled = True; raise
        
        for attempt in range(retries + 1):
            sha, sent, cancelled, start = hashlib.sha256(), 0, False, time.time()
            try:
                d = aiohttp.FormData()
                d.add_field('file', sender(), filename=name)
                
                async with (await self._session()).post(
                    f"{self.server_url}/upload", data=d,
                    timeout=aiohttp.ClientTimeout(total=timeout, sock_read=30)
                ) as r:
                    if r.status != 200: raise TransferError(await r.text())
                    data = await r.json()
                    if sha.hexdigest() != data['checksum']: raise ChecksumError("Контрольные суммы не совпадают!")
                    if (t := time.time() - start) > 0: self.last_speed = sent / t
                    return data
            except asyncio.TimeoutError:
                timeout = int(timeout * 1.5)
                if attempt == retries: raise TimeoutError(f"Таймаут: отправлено {sent}/{size}")
            except (ConnectionError, ChecksumError): raise
            except Exception as e:
                if attempt == retries: raise TransferError(str(e))
            if attempt < retries: await asyncio.sleep(2 ** attempt)
    
    async def download(self, remote: str, local: str, progress: Callable = None, retries=2) -> bool:
        local, tmp = Path(local), Path(str(local) + ".tmp")
        enc = self._encode(remote)
        
        for attempt in range(retries + 1):
            try:
                s = await self._session()
                
                async with s.get(f"{self.server_url}/checksum/{enc}", timeout=aiohttp.ClientTimeout(total=10)) as r:
                    if r.status != 200: raise FileNotFoundError(remote)
                    expected = (await r.json())['checksum']
                
                async with s.head(f"{self.server_url}/download/{enc}", timeout=aiohttp.ClientTimeout(total=10)) as r:
                    size = int(r.headers.get('Content-Length', 0))
                
                timeout = self._timeout(size)
                sha, downloaded, start = hashlib.sha256(), 0, time.time()
                
                async with s.get(f"{self.server_url}/download/{enc}",
                    timeout=aiohttp.ClientTimeout(total=timeout, sock_read=30)) as r:
                    if r.status != 200: raise TransferError(f"Ошибка: {r.status}")
                    
                    if tmp.exists(): tmp.unlink()
                    async with aiofiles.open(tmp, 'wb') as f:
                        async for ch in r.content.iter_chunked(CHUNK_SIZE):
                            await f.write(ch); sha.update(ch); downloaded += len(ch)
                            if progress:
                                await asyncio.get_event_loop().run_in_executor(None, progress, downloaded, size)
                
                if sha.hexdigest() != expected:
                    tmp.unlink(); raise ChecksumError("Контрольные суммы не совпадают!")
                
                if local.exists(): local.unlink()
                tmp.rename(local)
                if (t := time.time() - start) > 0: self.last_speed = downloaded / t
                return True
            except (FileNotFoundError, ChecksumError): raise
            except asyncio.TimeoutError:
                if attempt == retries: raise TimeoutError(f"Таймаут: скачано {downloaded}/{size}")
            except Exception as e:
                if attempt == retries: raise TransferError(str(e))
            if tmp.exists(): tmp.unlink()
            if attempt < retries: await asyncio.sleep(2 ** attempt)
        return False
    
    async def list_files(self) -> List[Dict]:
        async with (await self._session()).get(f"{self.server_url}/list", timeout=aiohttp.ClientTimeout(total=10)) as r:
            files = await r.json()
            for f in files:
                if '%' in (n := f.get('name', '')):
                    d = n
                    while d != (prev := d): d = unquote(prev)
                    f['name'] = d
            return files
    
    async def delete(self, filename: str) -> bool:
        enc = self._encode(filename)
        async with (await self._session()).delete(
            f"{self.server_url}/delete/{enc}", timeout=aiohttp.ClientTimeout(total=10)
        ) as r:
            return r.status == 200
    
    async def health(self) -> Dict:
        async with (await self._session()).get(f"{self.server_url}/health", timeout=aiohttp.ClientTimeout(total=5)) as r:
            return await r.json()
    
    @staticmethod
    def fmt_size(b: float) -> str:
        for u in ['Б', 'КБ', 'МБ', 'ГБ']:
            if b < 1024: return f"{b:.1f} {u}"
            b /= 1024
        return f"{b:.1f} ТБ"
    
    @staticmethod
    def fmt_time(s: float) -> str:
        if s < 60: return f"{s:.0f}с"
        if s < 3600: return f"{s/60:.1f}м"
        return f"{s/3600:.1f}ч"