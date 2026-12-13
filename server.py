import os
import logging
from pathlib import Path
from datetime import datetime
from logging.handlers import RotatingFileHandler

from dotenv import load_dotenv
from mcp.server.mcpserver import MCPServer


# ==================================================
# Configuration
# ==================================================

BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env")

SERVER_NAME = os.getenv(
    "MCP_SERVER_NAME", "windows-filesystem"
)

TRANSPORT = os.getenv("MCP_TRANSPORT", "stdio")
HOST = os.getenv("MCP_HOST", "127.0.0.1")
PORT = int(os.getenv("MCP_PORT", "8765"))

ROOT = Path(os.environ["FILESYSTEM_ROOT"]).resolve()

READ_ONLY = (
    os.getenv("FILESYSTEM_READ_ONLY", "true").lower() == "true"
)

MAX_FILE_SIZE = (
    int(os.getenv("FILESYSTEM_MAX_FILE_SIZE_MB", "10"))
    * 1024 * 1024
)

MAX_RESULTS = int(
    os.getenv("FILESYSTEM_MAX_RESULTS", "500")
)

if not ROOT.is_dir():
    raise RuntimeError(f"Invalid root directory: {ROOT}")

# ==================================================
# Logging
# ==================================================

LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(exist_ok=True)

logger = logging.getLogger(SERVER_NAME)
logger.setLevel(logging.INFO)

handler = RotatingFileHandler(
    LOG_DIR / "filesystem.log",
    maxBytes=10 * 1024 * 1024,
    backupCount=5,
    encoding="utf-8"
)

handler.setFormatter(
    logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s"
    )
)

logger.addHandler(handler)
logger.propagate = False

# ==================================================
# MCP Server
# ==================================================

mcp = MCPServer(
    name=SERVER_NAME,
    version="1.0.0",
    description="Windows local filesystem MCP server"
)

# ==================================================
# Security
# ==================================================

def safe_path(path: str = ".") -> Path:

    requested = Path(path)

    if requested.anchor or ":" in path:
        raise PermissionError("Absolute paths and alternate streams are denied")

    target = (ROOT / requested).resolve()

    if not target.is_relative_to(ROOT):
        logger.warning("ACCESS_DENIED path=%r", path)
        raise PermissionError("Access outside allowed root")

    return target


def relative_path(path: Path) -> str:
    return str(path.relative_to(ROOT))


def check_write_permission():

    if READ_ONLY:
        raise PermissionError("Read-only mode is enabled")


# ==================================================
# MCP Tools
# ==================================================

@mcp.tool()
def server_info() -> dict:
    """MCP 서버의 설정 및 접근 가능 경로를 조회합니다."""

    return {
        "server_name": SERVER_NAME,
        "transport": TRANSPORT,
        "root": str(ROOT),
        "read_only": READ_ONLY,
        "max_file_size_mb": MAX_FILE_SIZE // 1024 // 1024,
        "max_results": MAX_RESULTS
    }


@mcp.tool()
def list_files(path: str = ".") -> list[dict]:
    """지정된 디렉터리의 파일 및 폴더 목록을 조회합니다."""

    target = safe_path(path)

    if not target.is_dir():
        raise NotADirectoryError(path)

    logger.info("LIST path=%r", path)

    results = []

    for item in target.iterdir():

        if len(results) >= MAX_RESULTS:
            break

        try:
            resolved = item.resolve()

            if not resolved.is_relative_to(ROOT):
                continue

            stat = item.stat()

            results.append({
                "name": item.name,
                "path": relative_path(item),
                "type": "directory" if item.is_dir() else "file",
                "size_bytes": stat.st_size if item.is_file() else None,
                "modified_at": datetime.fromtimestamp(
                    stat.st_mtime
                ).isoformat()
            })

        except (OSError, RuntimeError):
            continue

    return results


@mcp.tool()
def read_file(path: str) -> str:
    """지정된 텍스트 파일의 내용을 읽습니다."""

    target = safe_path(path)

    if not target.is_file():
        raise FileNotFoundError(path)

    if target.stat().st_size > MAX_FILE_SIZE:
        raise ValueError("File size exceeds configured limit")

    logger.info("READ path=%r", path)

    with target.open("rb") as file:
        data = file.read(MAX_FILE_SIZE + 1)

    if len(data) > MAX_FILE_SIZE:
        raise ValueError("File size exceeds configured limit")

    if b"\x00" in data:
        raise ValueError("Binary files are not supported")

    for encoding in ("utf-8-sig", "cp949"):

        try:
            return data.decode(encoding)

        except UnicodeDecodeError:
            continue

    raise ValueError("Unsupported text encoding")


@mcp.tool()
def search_files(keyword: str, path: str = ".") -> list[dict]:
    """파일명에 검색어가 포함된 파일을 하위 경로에서 검색합니다."""

    target = safe_path(path)

    if not target.is_dir():
        raise NotADirectoryError(path)

    logger.info("SEARCH path=%r keyword=%r", path, keyword)

    results = []

    for item in target.rglob("*"):

        if len(results) >= MAX_RESULTS:
            break

        try:
            if not item.resolve().is_relative_to(ROOT):
                continue

            if not item.is_file():
                continue

            if keyword.lower() not in item.name.lower():
                continue

            results.append({
                "name": item.name,
                "path": relative_path(item),
                "size_bytes": item.stat().st_size
            })

        except (OSError, RuntimeError):
            continue

    return results


@mcp.tool()
def get_file_info(path: str) -> dict:
    """파일 또는 디렉터리의 상세 정보를 조회합니다."""

    target = safe_path(path)
    stat = target.stat()

    logger.info("INFO path=%r", path)

    return {
        "name": target.name,
        "path": relative_path(target),
        "type": "directory" if target.is_dir() else "file",
        "extension": target.suffix,
        "size_bytes": stat.st_size if target.is_file() else None,
        "created_at": datetime.fromtimestamp(
            stat.st_ctime
        ).isoformat(),
        "modified_at": datetime.fromtimestamp(
            stat.st_mtime
        ).isoformat()
    }


@mcp.tool()
def write_file(path: str, content: str) -> dict:
    """텍스트 파일을 생성하거나 수정합니다."""

    check_write_permission()

    target = safe_path(path)
    data = content.encode("utf-8")

    if len(data) > MAX_FILE_SIZE:
        raise ValueError("Content exceeds configured limit")

    target.write_bytes(data)

    logger.info("WRITE path=%r", path)

    return {
        "status": "success",
        "path": relative_path(target),
        "size_bytes": len(data)
    }


@mcp.tool()
def create_directory(path: str) -> dict:
    """새로운 디렉터리를 생성합니다."""

    check_write_permission()

    target = safe_path(path)

    target.mkdir(parents=True, exist_ok=True)

    logger.info("MKDIR path=%r", path)

    return {
        "status": "success",
        "path": relative_path(target)
    }


# ==================================================
# Entry Point
# ==================================================

if __name__ == "__main__":

    logger.info(
        "SERVER_START transport=%s root=%s read_only=%s",
        TRANSPORT,
        ROOT,
        READ_ONLY
    )

    if TRANSPORT == "stdio":

        mcp.run(transport="stdio")

    elif TRANSPORT == "streamable-http":

        if HOST != "127.0.0.1":
            raise RuntimeError("Only loopback binding is currently allowed")

        mcp.run(
            transport="streamable-http",
            host=HOST,
            port=PORT
        )

    else:

        raise ValueError(
            f"Unsupported transport: {TRANSPORT}"
        )