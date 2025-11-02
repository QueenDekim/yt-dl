"""
Cookie Manager для автоматического обновления cookies YouTube.

Использует Playwright для headless браузера и поддерживает:
- Загрузку существующих cookies из Netscape формата
- Периодическое обновление cookies через реальный браузер
- Автоматическое сохранение обновленных cookies
"""
import asyncio
import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, List, Dict
import http.cookiejar

from playwright.async_api import async_playwright, Browser, BrowserContext

logger = logging.getLogger(__name__)


class CookieManager:
    """Управляет cookies для yt-dlp через headless браузер."""
    
    def __init__(
        self,
        cookies_file: str = "cookies.txt",
        refresh_interval_hours: int = 6,
        auto_refresh: bool = True
    ):
        """
        Args:
            cookies_file: Путь к файлу cookies в Netscape формате
            refresh_interval_hours: Интервал обновления cookies (в часах)
            auto_refresh: Автоматически обновлять cookies в фоне
        """
        self.cookies_file = Path(cookies_file)
        self.refresh_interval = timedelta(hours=refresh_interval_hours)
        self.auto_refresh = auto_refresh
        self.last_refresh: Optional[datetime] = None
        self._refresh_task: Optional[asyncio.Task] = None
        self._browser: Optional[Browser] = None
        self._playwright = None
        
    async def initialize(self):
        """Инициализация менеджера и запуск автообновления."""
        logger.info("Initializing Cookie Manager...")
        
        # Проверяем наличие файла cookies
        if not self.cookies_file.exists():
            logger.warning(f"Cookies file not found: {self.cookies_file}")
            logger.info("Please export cookies from your browser using an extension like 'Get cookies.txt LOCALLY'")
            return
        
        # Загружаем браузер один раз
        try:
            self._playwright = await async_playwright().start()
            self._browser = await self._playwright.chromium.launch(
                headless=True,
                args=['--no-sandbox', '--disable-dev-shm-usage']
            )
            logger.info("Headless browser initialized")
        except Exception as e:
            logger.error(f"Failed to initialize Playwright: {e}")
            logger.info("Cookie refresh will be disabled. Install with: playwright install chromium")
            return
        
        # Запускаем автообновление если включено
        if self.auto_refresh:
            self._refresh_task = asyncio.create_task(self._auto_refresh_loop())
            logger.info(f"Auto-refresh enabled (interval: {self.refresh_interval.total_seconds()/3600}h)")
    
    async def shutdown(self):
        """Остановка менеджера и закрытие браузера."""
        logger.info("Shutting down Cookie Manager...")
        
        if self._refresh_task:
            self._refresh_task.cancel()
            try:
                await self._refresh_task
            except asyncio.CancelledError:
                pass
        
        if self._browser:
            try:
                await self._browser.close()
            except Exception as e:
                logger.warning(f"Could not close browser cleanly: {e}")
        
        if self._playwright:
            try:
                await self._playwright.stop()
            except Exception as e:
                logger.warning(f"Could not stop playwright cleanly: {e}")
        
        logger.info("Cookie Manager shut down")
    
    def _parse_netscape_cookies(self) -> List[Dict]:
        """Парсит cookies из Netscape формата в формат Playwright."""
        cookies = []
        
        try:
            with open(self.cookies_file, 'r') as f:
                for line in f:
                    line = line.strip()
                    # Пропускаем комментарии и пустые строки
                    if not line or line.startswith('#'):
                        continue
                    
                    parts = line.split('\t')
                    if len(parts) != 7:
                        continue
                    
                    domain, _, path, secure, expires, name, value = parts
                    
                    cookie = {
                        'name': name,
                        'value': value,
                        'domain': domain,
                        'path': path,
                        'expires': int(expires) if expires != '0' else -1,
                        'httpOnly': False,
                        'secure': secure.upper() == 'TRUE',
                        'sameSite': 'None' if secure.upper() == 'TRUE' else 'Lax'
                    }
                    cookies.append(cookie)
            
            logger.info(f"Parsed {len(cookies)} cookies from {self.cookies_file}")
            return cookies
            
        except Exception as e:
            logger.error(f"Failed to parse cookies: {e}")
            return []
    
    def _save_netscape_cookies(self, cookies: List[Dict]):
        """Сохраняет cookies в Netscape формат."""
        try:
            with open(self.cookies_file, 'w') as f:
                f.write("# Netscape HTTP Cookie File\n")
                f.write("# This file is generated by Cookie Manager\n")
                f.write(f"# Updated: {datetime.now().isoformat()}\n\n")
                
                for cookie in cookies:
                    domain = cookie.get('domain', '')
                    path = cookie.get('path', '/')
                    secure = 'TRUE' if cookie.get('secure', False) else 'FALSE'
                    expires = str(cookie.get('expires', 0))
                    name = cookie.get('name', '')
                    value = cookie.get('value', '')
                    
                    # Формат: domain flag path secure expires name value
                    flag = 'TRUE' if domain.startswith('.') else 'FALSE'
                    line = f"{domain}\t{flag}\t{path}\t{secure}\t{expires}\t{name}\t{value}\n"
                    f.write(line)
            
            logger.info(f"Saved {len(cookies)} cookies to {self.cookies_file}")
            
        except Exception as e:
            logger.error(f"Failed to save cookies: {e}")
    
    async def refresh_cookies(self) -> bool:
        """
        Обновляет cookies через headless браузер.
        
        Returns:
            True если cookies успешно обновлены
        """
        if not self._browser:
            logger.warning("Browser not initialized, skipping cookie refresh")
            return False
        
        logger.info("Refreshing cookies...")
        
        try:
            # Создаем новый контекст
            context = await self._browser.new_context()
            
            # Загружаем существующие cookies
            existing_cookies = self._parse_netscape_cookies()
            if existing_cookies:
                await context.add_cookies(existing_cookies)
                logger.info("Loaded existing cookies into browser context")
            
            # Открываем YouTube для обновления cookies
            page = await context.new_page()
            
            try:
                logger.info("Visiting YouTube to refresh cookies...")
                await page.goto('https://www.youtube.com', timeout=30000, wait_until='domcontentloaded')
                
                # Ждем немного чтобы cookies обновились
                await asyncio.sleep(3)
                
                # Получаем обновленные cookies
                new_cookies = await context.cookies()
                
                # Фильтруем только YouTube cookies
                youtube_cookies = [
                    c for c in new_cookies 
                    if 'youtube.com' in c.get('domain', '') or 'google.com' in c.get('domain', '')
                ]
                
                if youtube_cookies:
                    self._save_netscape_cookies(youtube_cookies)
                    self.last_refresh = datetime.now()
                    logger.info(f"Successfully refreshed {len(youtube_cookies)} YouTube cookies")
                    return True
                else:
                    logger.warning("No YouTube cookies found after refresh")
                    return False
                    
            finally:
                await page.close()
                await context.close()
                
        except Exception as e:
            logger.error(f"Failed to refresh cookies: {e}")
            return False
    
    async def _auto_refresh_loop(self):
        """Фоновая задача для автоматического обновления cookies."""
        while True:
            try:
                # Ждем до следующего обновления
                if self.last_refresh:
                    next_refresh = self.last_refresh + self.refresh_interval
                    wait_seconds = (next_refresh - datetime.now()).total_seconds()
                    if wait_seconds > 0:
                        logger.info(f"Next cookie refresh in {wait_seconds/3600:.1f} hours")
                        await asyncio.sleep(wait_seconds)
                else:
                    # Первое обновление через 5 минут после запуска
                    logger.info("First cookie refresh scheduled in 5 minutes")
                    await asyncio.sleep(300)
                
                # Обновляем cookies
                await self.refresh_cookies()
                
            except asyncio.CancelledError:
                logger.info("Cookie refresh loop cancelled")
                break
            except Exception as e:
                logger.error(f"Error in auto-refresh loop: {e}")
                # При ошибке ждем час перед следующей попыткой
                await asyncio.sleep(3600)
    
    def is_cookies_valid(self) -> bool:
        """Проверяет существование файла cookies."""
        return self.cookies_file.exists()
    
    async def force_refresh(self):
        """Принудительное обновление cookies (вызывается вручную)."""
        logger.info("Force refresh requested")
        return await self.refresh_cookies()


# Глобальный экземпляр менеджера
_cookie_manager: Optional[CookieManager] = None


async def get_cookie_manager(
    cookies_file: str = "cookies.txt",
    refresh_interval_hours: int = 6,
    auto_refresh: bool = True
) -> CookieManager:
    """
    Получить глобальный экземпляр Cookie Manager.
    
    Args:
        cookies_file: Путь к файлу cookies
        refresh_interval_hours: Интервал обновления (часы)
        auto_refresh: Включить автообновление
    """
    global _cookie_manager
    
    if _cookie_manager is None:
        _cookie_manager = CookieManager(
            cookies_file=cookies_file,
            refresh_interval_hours=refresh_interval_hours,
            auto_refresh=auto_refresh
        )
        await _cookie_manager.initialize()
    
    return _cookie_manager


async def shutdown_cookie_manager():
    """Остановить глобальный Cookie Manager."""
    global _cookie_manager
    if _cookie_manager:
        await _cookie_manager.shutdown()
        _cookie_manager = None
