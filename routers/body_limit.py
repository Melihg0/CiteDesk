"""
İstek gövdesi boyut sınırı. Gövde okunurken sayılır; sınır aşılınca okuma durur ve 413 döner.
Böylece sınırdan büyük bir gövde sunucunun belleğine ya da geçici diskine tamamen alınmaz.
"""
from fastapi import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from core.config import settings
from core.errors import FileTooLargeError

UPLOAD_PATH: str = "/api/documents/upload-pdf"


class BodyTooLargeError(HTTPException):
    """
    Gövde okunurken fırlatılır. FastAPI okuma sırasında yalnızca HTTPException'ı olduğu gibi geçirir;
    kullanıcıya dönecek uygulama hatası app_error alanındadır.
    """

    def __init__(self, app_error: FileTooLargeError) -> None:
        super().__init__(status_code=413)
        self.app_error = app_error


class RequestBodyLimit:
    """Yükleme isteğine dosya sınırı kadar, diğer isteklere küçük bir gövde sınırı uygular."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        is_upload: bool = scope["path"] == UPLOAD_PATH
        limit: int = (
            settings.MAX_UPLOAD_BYTES + settings.UPLOAD_BODY_OVERHEAD_BYTES if is_upload
            else settings.MAX_REQUEST_BODY_BYTES
        )
        received: int = 0

        async def limited_receive() -> Message:
            nonlocal received
            message: Message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise BodyTooLargeError(
                        FileTooLargeError("file_too_large", limit=settings.MAX_UPLOAD_BYTES // (1024 * 1024))
                        if is_upload else FileTooLargeError("request_too_large")
                    )
            return message

        await self.app(scope, limited_receive, send)
