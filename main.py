import os
import re
import asyncio
import logging
import json
from pathlib import Path
from typing import Dict, Optional, AsyncGenerator

from fastapi import FastAPI, Query, HTTPException, Request
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.templating import Jinja2Templates
from fastapi.middleware.cors import CORSMiddleware

from cookie_manager import get_cookie_manager, shutdown_cookie_manager

# Configure logging
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=LOG_LEVEL,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger(__name__)

# Константы
YOUTUBE_VIDEO_ID_REGEX = re.compile(r"^[a-zA-Z0-9_-]{11}$")
MAX_FILE_SIZE_BYTES = 1.9 * 1024 * 1024 * 1024  # 1.9 GB
CHUNK_SIZE = 1024 * 1024  # 1MB chunks
STATS_FILE = Path("stats.json")
stats_lock = asyncio.Lock()

app = FastAPI(title="YouTube Downloader - Streaming Mode")

# Настройка CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Разрешает все источники
    allow_credentials=True,
    allow_methods=["*"],  # Разрешает все методы
    allow_headers=["*"],  # Разрешает все заголовки
)

templates = Jinja2Templates(directory="templates")


@app.on_event("startup")
async def startup_event():
    """Инициализация при запуске приложения."""
    logger.info("Starting YouTube Downloader (Streaming Mode)...")
    
    # Инициализируем Cookie Manager
    refresh_interval = int(os.getenv("COOKIE_REFRESH_HOURS", "6"))
    auto_refresh = os.getenv("COOKIE_AUTO_REFRESH", "true").lower() == "true"
    
    cookie_manager = await get_cookie_manager(
        cookies_file="cookies.txt",
        refresh_interval_hours=refresh_interval,
        auto_refresh=auto_refresh
    )
    
    if cookie_manager.is_cookies_valid():
        logger.info("Cookie Manager initialized successfully")
    else:
        logger.warning("No cookies file found. Some videos may not be accessible.")


@app.on_event("shutdown")
async def shutdown_event():
    logger.info("Shutting down...")
    await shutdown_cookie_manager()
    logger.info("Shutdown complete.")


def validate_video_id(vid: str) -> str:
    """Извлекает и валидирует video ID из URL или просто ID."""
    
    # 1. Проверяем, не является ли это уже просто ID
    if YOUTUBE_VIDEO_ID_REGEX.match(vid):
        return vid

    # 2. Пытаемся извлечь ID из URL (включая shorts)
    url_patterns = [
        re.compile(r'(?:https?:\/\/)?(?:www\.)?youtube\.com\/watch\?v=([a-zA-Z0-9_-]{11})'),
        re.compile(r'(?:https?:\/\/)?youtu\.be\/([a-zA-Z0-9_-]{11})'),
        re.compile(r'(?:https?:\/\/)?(?:www\.)?youtube\.com\/shorts\/([a-zA-Z0-9_-]{11})'),
    ]
    
    for pattern in url_patterns:
        match = pattern.search(vid)
        if match:
            return match.group(1)

    # 3. Если ничего не подошло
    raise HTTPException(status_code=400, detail=f"Invalid YouTube URL or video ID: '{vid}'")


async def get_video_info(video_id: str) -> Dict:
    """
    Получает информацию о видео через yt-dlp --dump-json.
    Возвращает размер, название, длительность и т.д.
    """
    youtube_url = f"https://youtu.be/{video_id}"
    
    ydl_opts = [
        "yt-dlp",
        "--dump-json",
        "--no-playlist",
        "--format", "best[ext=mp4]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best",
    ]
    
    # Добавляем cookies если есть
    cookies_file = Path("cookies.txt")
    if cookies_file.exists():
        ydl_opts.extend(["--cookies", str(cookies_file)])
    
    ydl_opts.append(youtube_url)
    
    try:
        process = await asyncio.create_subprocess_exec(
            *ydl_opts,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        
        stdout, stderr = await process.communicate()
        
        if process.returncode != 0:
            error_msg = stderr.decode('utf-8', errors='ignore')
            logger.error(f"Failed to get video info: {error_msg}")
            raise HTTPException(status_code=500, detail=f"Failed to get video info: {error_msg}")
        
        # Парсим JSON
        info = json.loads(stdout.decode('utf-8'))
        
        # Извлекаем нужные данные
        filesize = info.get('filesize') or info.get('filesize_approx') or 0
        title = info.get('title', 'Unknown')
        duration = info.get('duration', 0)
        format_note = info.get('format_note', '')
        
        return {
            "video_id": video_id,
            "title": title,
            "filesize": filesize,
            "filesize_mb": round(filesize / (1024 * 1024), 2),
            "filesize_gb": round(filesize / (1024 * 1024 * 1024), 2),
            "duration": duration,
            "format_note": format_note,
            "url": youtube_url
        }
        
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse video info JSON: {e}")
        raise HTTPException(status_code=500, detail="Failed to parse video information")
    except Exception as e:
        logger.error(f"Error getting video info: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# === Статистика ===

async def read_stats() -> Dict:
    async with stats_lock:
        if not STATS_FILE.exists():
            return {"downloads": 0}
        try:
            with open(STATS_FILE, 'r') as f:
                return json.load(f)
        except (json.JSONDecodeError, FileNotFoundError):
            return {"downloads": 0}

async def write_stats(data: Dict):
    async with stats_lock:
        with open(STATS_FILE, 'w') as f:
            json.dump(data, f, indent=4)

@app.get("/stats")
async def get_stats():
    """Получить статистику загрузок."""
    return await read_stats()

@app.post("/stats/increment-download")
async def increment_download_count():
    """Увеличить счетчик загрузок."""
    stats = await read_stats()
    stats["downloads"] = stats.get("downloads", 0) + 1
    await write_stats(stats)
    return stats


# === Роуты ===

@app.get("/", response_class=HTMLResponse)
async def index_page(request: Request):
    """Главная страница."""
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/favicon")
async def favicon():
    """Favicon."""
    from fastapi.responses import Response
    favicon_path = Path("templates/favicon.svg")
    if favicon_path.exists():
        with open(favicon_path, "r") as f:
            svg_content = f.read()
        return Response(content=svg_content, media_type="image/svg+xml")
    raise HTTPException(404, "Favicon not found")


@app.get("/video-info")
async def video_info_endpoint(url: str = Query(...)):
    """
    API endpoint для получения информации о видео по URL.
    Проверяет размер файла перед загрузкой.
    """
    video_id = validate_video_id(url)
    info = await get_video_info(video_id)
    
    # Проверяем размер
    if info["filesize"] > MAX_FILE_SIZE_BYTES:
        info["size_limit_exceeded"] = True
        info["max_size_gb"] = 1.9
    else:
        info["size_limit_exceeded"] = False
    
    return info


@app.get("/download/{video_id}", response_class=HTMLResponse)
async def download_page(request: Request, video_id: str):
    """Страница загрузки видео (streaming)."""
    video_id = validate_video_id(video_id)
    return templates.TemplateResponse("stream_progress.html", {
        "request": request,
        "video_id": video_id
    })


@app.get("/watch", response_class=HTMLResponse)
async def watch_page(request: Request, v: str = Query(...)):
    """Совместимость с YouTube URL формат."""
    video_id = validate_video_id(v)
    return templates.TemplateResponse("stream_progress.html", {
        "request": request,
        "video_id": video_id
    })


@app.get("/shorts/{video_id}", response_class=HTMLResponse)
async def shorts_page(request: Request, video_id: str):
    """Эндпоинт для ссылок формата /shorts/VIDEO_ID."""
    video_id = validate_video_id(video_id)
    return templates.TemplateResponse("stream_progress.html", {
        "request": request,
        "video_id": video_id
    })


@app.get("/{video_id}", response_class=HTMLResponse)
async def short_url_page(request: Request, video_id: str):
    """Короткий URL формат."""
    video_id = validate_video_id(video_id)
    return templates.TemplateResponse("stream_progress.html", {
        "request": request,
        "video_id": video_id
    })


@app.get("/stream/{video_id}")
async def stream_video(video_id: str):
    """
    Streaming загрузка видео без временных файлов.
    Видео передаётся частями напрямую от yt-dlp в браузер.
    """
    video_id = validate_video_id(video_id)
    youtube_url = f"https://youtu.be/{video_id}"
    
    async def generate_video_stream() -> AsyncGenerator[bytes, None]:
        """Генератор для streaming видео через yt-dlp stdout."""
        
        ydl_opts = [
            "yt-dlp",
            "--format", "best[ext=mp4]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best",
            "--no-playlist",
            "--output", "-",  # Вывод в stdout
            "--quiet",
            "--no-warnings",
        ]
        
        # Добавляем cookies если есть
        cookies_file = Path("cookies.txt")
        if cookies_file.exists():
            ydl_opts.extend(["--cookies", str(cookies_file)])
        
        ydl_opts.append(youtube_url)
        
        try:
            # Запускаем yt-dlp как subprocess с stdout pipe
            process = await asyncio.create_subprocess_exec(
                *ydl_opts,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE
            )
            
            # Читаем и отправляем данные chunks
            total_bytes = 0
            while True:
                chunk = await process.stdout.read(CHUNK_SIZE)
                if not chunk:
                    break
                
                total_bytes += len(chunk)
                
                # Проверяем лимит размера во время загрузки
                if total_bytes > MAX_FILE_SIZE_BYTES:
                    process.kill()
                    logger.error(f"File size exceeded during download: {total_bytes / (1024**3):.2f}GB")
                    break
                
                yield chunk
            
            # Ждем завершения процесса
            await process.wait()
            
            if process.returncode != 0:
                stderr = await process.stderr.read()
                error_msg = stderr.decode('utf-8', errors='ignore')
                logger.error(f"yt-dlp streaming failed: {error_msg}")
                
        except Exception as e:
            logger.error(f"Streaming error: {e}")
            raise
    
    return StreamingResponse(
        generate_video_stream(),
        media_type="video/mp4",
        headers={
            "Content-Disposition": f'attachment; filename="{video_id}.mp4"',
            "Cache-Control": "no-cache",
        }
    )


# === Cookie Management Endpoints ===

@app.post("/cookies/refresh")
async def refresh_cookies_endpoint():
    """Принудительное обновление cookies."""
    cookie_manager = await get_cookie_manager()
    success = await cookie_manager.force_refresh()
    
    if success:
        return {"message": "Cookies refreshed successfully"}
    else:
        raise HTTPException(500, "Failed to refresh cookies")


@app.get("/cookies/status")
async def cookies_status():
    """Проверка статуса cookies."""
    cookie_manager = await get_cookie_manager()
    
    return {
        "cookies_file_exists": cookie_manager.is_cookies_valid(),
        "last_refresh": cookie_manager.last_refresh.isoformat() if cookie_manager.last_refresh else None,
        "auto_refresh_enabled": cookie_manager.auto_refresh,
        "refresh_interval_hours": cookie_manager.refresh_interval.total_seconds() / 3600
    }
