"""The other services, as for characters, and the attachments, which Qwen Chat keeps and reads."""

from __future__ import annotations

from typing import Any, BinaryIO, Mapping

import httpx

from poly_character.studio import Studio as Services, StudioError

FILES = "/api/qwen-chat/files"


class Studio(Services):
    async def upload(self, name: str, file: BinaryIO, media_type: str) -> dict[str, Any]:
        return await self._json("Qwen Chat", "POST", FILES, files={"file": (name, file, media_type)})

    async def keep(self, file_id: str) -> dict[str, Any]:
        """So that it stays as long as a message here has it."""
        return await self._json("Qwen Chat", "POST", f"{FILES}/{file_id}/keep")

    async def parts(self, file: dict[str, Any]) -> list[dict[str, Any]]:
        """An attachment as the model gets it."""
        try:
            return await self._json("Qwen Chat", "GET", f"{FILES}/{file['id']}/parts")
        except StudioError as e:
            if e.status != 404:
                raise
            return [{"type": "text", "text": f"(The attachment \"{file['name']}\" is no longer there.)\n"}]

    async def delete_file(self, file_id: str) -> bool:
        """Whether it is gone."""
        try:
            await self._json("Qwen Chat", "DELETE", f"{FILES}/{file_id}")
        except StudioError as e:
            return e.status == 404
        return True

    async def open_file(self, file_id: str, headers: Mapping[str, str]) -> httpx.Response:
        """As it was uploaded. The answer is still to be read, and closed."""
        try:
            return await self.client.send(self.client.build_request("GET", f"{FILES}/{file_id}", headers=headers), stream=True)
        except httpx.HTTPError as e:
            raise StudioError("AI Studio's gateway can't be reached") from e
