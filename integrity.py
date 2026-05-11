import aiofiles
import hashlib
import logging
from pathlib import Path

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("integrity")

CHUNK_SIZE = 512 * 1024

class IntegrityChecker:
    @staticmethod
    def compute_checksum(file_path: str, algorithm: str = 'sha256') -> str:
        hash_obj = hashlib.new(algorithm)
        file_path = Path(file_path)
        
        if not file_path.exists():
            raise FileNotFoundError(f"Файл {file_path} не найден")
        
        with open(file_path, 'rb') as f:
            while chunk := f.read(CHUNK_SIZE):
                hash_obj.update(chunk)
        
        checksum = hash_obj.hexdigest()
        logger.info(f"Вычислена {algorithm} для {file_path.name}: {checksum}")
        return checksum
    
    @staticmethod
    async def compute_checksum_async(file_path: str, algorithm: str = 'sha256') -> str:
        hash_obj = hashlib.new(algorithm)
        file_path = Path(file_path)
        
        if not file_path.exists():
            raise FileNotFoundError(f"Файл {file_path} не найден")
        
        async with aiofiles.open(file_path, 'rb') as f:
            while chunk := await f.read(CHUNK_SIZE):
                hash_obj.update(chunk)
        
        checksum = hash_obj.hexdigest()
        logger.info(f"Вычислена {algorithm} для {file_path.name}: {checksum}")
        return checksum
    
    @staticmethod
    def verify_checksum(file_path: str, expected_checksum: str, algorithm: str = 'sha256') -> bool:
        actual = IntegrityChecker.compute_checksum(file_path, algorithm)
        is_valid = actual == expected_checksum
        logger.info(f"Проверка для {Path(file_path).name}: {'ПРОЙДЕНА' if is_valid else 'ПРОВАЛЕНА'}")
        return is_valid
    
    @staticmethod
    async def verify_checksum_async(file_path: str, expected_checksum: str, algorithm: str = 'sha256') -> bool:
        actual = await IntegrityChecker.compute_checksum_async(file_path, algorithm)
        is_valid = actual == expected_checksum
        logger.info(f"Проверка для {Path(file_path).name}: {'ПРОЙДЕНА' if is_valid else 'ПРОВАЛЕНА'}")
        return is_valid
    
    @staticmethod
    def get_file_size(file_path: str) -> int:
        return Path(file_path).stat().st_size
    
    @staticmethod
    def compare_files(file1: str, file2: str) -> bool:
        checksum1 = IntegrityChecker.compute_checksum(file1)
        checksum2 = IntegrityChecker.compute_checksum(file2)
        return checksum1 == checksum2