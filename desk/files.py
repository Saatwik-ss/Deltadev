"""Adapt synchronous WhiteNoise and chart files to bounded ASGI chunks."""

import asyncio

from django.core.handlers.asgi import ASGIRequest
from django.http import FileResponse


async def chunks(source):
    while (part := await asyncio.to_thread(next, source, None)) is not None:
        yield part


def stream_files(get_response):
    def serve(request):
        response = get_response(request)
        if (
            isinstance(request, ASGIRequest)
            and isinstance(response, FileResponse)
            and not response.is_async
        ):
            response.block_size = 65536
            response.streaming_content = chunks(iter(response.streaming_content))
        return response

    return serve
