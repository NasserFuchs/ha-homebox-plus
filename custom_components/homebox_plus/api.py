"""Async client for the Homebox REST API (entities API, v0.26+)."""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

import aiohttp

from .const import API_KEY_EXPIRY, API_KEY_NAME

REQUEST_TIMEOUT = 30
PAGE_SIZE = 500

# Fields accepted by PUT /v1/entities/{id} (repo.EntityUpdate) that map 1:1 from repo.EntityOut.
_UPDATE_FIELDS = (
    "name",
    "description",
    "quantity",
    "insured",
    "archived",
    "assetId",
    "manufacturer",
    "modelNumber",
    "serialNumber",
    "notes",
    "purchaseFrom",
    "purchasePrice",
    "purchaseDate",
    "soldTo",
    "soldPrice",
    "soldDate",
    "soldNotes",
    "lifetimeWarranty",
    "warrantyExpires",
    "warrantyDetails",
    "syncChildEntityLocations",
)


class HomeboxError(Exception):
    """Base Homebox error."""


class HomeboxConnectionError(HomeboxError):
    """Homebox could not be reached."""


class HomeboxAuthError(HomeboxError):
    """Credentials were rejected."""


class HomeboxNotFoundError(HomeboxError):
    """The requested object does not exist."""


class HomeboxApiError(HomeboxError):
    """Homebox returned an unexpected error."""


def normalize_url(url: str) -> str:
    """Strip trailing slashes and a trailing /api from a user-entered URL."""
    url = url.strip().rstrip("/")
    if url.endswith("/api"):
        url = url[: -len("/api")]
    if not url.startswith(("http://", "https://")):
        url = f"http://{url}"
    return url


class HomeboxClient:
    """Minimal Homebox API client."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        url: str,
        token: str | None = None,
        verify_ssl: bool = True,
    ) -> None:
        self._session = session
        self.url = normalize_url(url)
        self._token = token
        self._ssl = None if verify_ssl else False

    @property
    def api_url(self) -> str:
        return f"{self.url}/api/v1"

    def web_url(self, kind: str, entity_id: str) -> str:
        """Link to an item or location in the Homebox web UI."""
        return f"{self.url}/{kind}/{entity_id}"

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | list[tuple[str, Any]] | None = None,
        json: Any = None,
        text: bool = False,
        auth: bool = True,
    ) -> Any:
        headers = {"Accept": "application/json"}
        if auth and self._token:
            token = self._token
            if not token.lower().startswith("bearer "):
                token = f"Bearer {token}"
            headers["Authorization"] = token
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                resp = await self._session.request(
                    method,
                    f"{self.api_url}{path}",
                    params=params,
                    json=json,
                    headers=headers,
                    ssl=self._ssl,
                )
                async with resp:
                    if resp.status in (401, 403):
                        raise HomeboxAuthError(f"Authentication failed ({resp.status})")
                    if resp.status == 404:
                        raise HomeboxNotFoundError(path)
                    if resp.status >= 400:
                        body = await resp.text()
                        raise HomeboxApiError(
                            f"{method} {path} returned {resp.status}: {body[:200]}"
                        )
                    if resp.status == 204:
                        return None
                    if text:
                        return await resp.text()
                    if "json" not in resp.content_type:
                        raise HomeboxApiError(
                            f"{method} {path} returned {resp.content_type}, is this a Homebox server?"
                        )
                    return await resp.json()
        except TimeoutError as err:
            raise HomeboxConnectionError(f"Timeout talking to {self.url}") from err
        except aiohttp.ClientError as err:
            raise HomeboxConnectionError(str(err)) from err

    # --- auth -------------------------------------------------------------

    async def login(self, username: str, password: str) -> str:
        """Log in with username/password and return a session token."""
        data = await self._request(
            "POST",
            "/users/login",
            json={"username": username, "password": password, "stayLoggedIn": False},
            auth=False,
        )
        self._token = data["token"]
        return self._token

    async def create_api_key(self, name: str = API_KEY_NAME) -> str:
        """Create a long-lived API key for the logged in user."""
        data = await self._request(
            "POST",
            "/users/self/api-keys",
            json={"name": name, "expiresAt": API_KEY_EXPIRY},
        )
        return data["token"]

    async def logout(self) -> None:
        with contextlib.suppress(HomeboxError):
            await self._request("POST", "/users/logout")

    # --- read -------------------------------------------------------------

    async def get_status(self) -> dict[str, Any]:
        return await self._request("GET", "/status", auth=False)

    async def get_self(self) -> dict[str, Any]:
        data = await self._request("GET", "/users/self")
        return data.get("item", data)

    async def get_group(self) -> dict[str, Any]:
        return await self._request("GET", "/groups")

    async def get_statistics(self) -> dict[str, Any]:
        return await self._request("GET", "/groups/statistics")

    async def get_tags(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/tags") or []

    async def get_entity_types(self) -> list[dict[str, Any]]:
        return await self._request("GET", "/entity-types") or []

    async def get_tree(self, with_items: bool = True) -> list[dict[str, Any]]:
        return (
            await self._request(
                "GET", "/entities/tree", params={"withItems": str(with_items).lower()}
            )
            or []
        )

    async def list_items(
        self,
        query: str | None = None,
        tag_ids: list[str] | None = None,
        parent_ids: list[str] | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Return all (or up to `limit`) items matching the filters."""
        results: list[dict[str, Any]] = []
        page = 1
        page_size = min(limit, PAGE_SIZE) if limit else PAGE_SIZE
        while True:
            params: list[tuple[str, Any]] = [("page", page), ("pageSize", page_size)]
            if query:
                params.append(("q", query))
            params.extend(("tags", t) for t in tag_ids or [])
            params.extend(("parentIds", p) for p in parent_ids or [])
            data = await self._request("GET", "/entities", params=params)
            batch = data.get("items") or []
            results.extend(batch)
            total = data.get("total") or 0
            if not batch or len(results) >= total or (limit and len(results) >= limit):
                break
            page += 1
        return results[:limit] if limit else results

    async def get_item(self, item_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/entities/{item_id}")

    async def get_item_path(self, item_id: str) -> list[dict[str, Any]]:
        return await self._request("GET", f"/entities/{item_id}/path") or []

    async def get_by_asset_id(self, asset_id: str) -> dict[str, Any] | None:
        try:
            data = await self._request("GET", f"/assets/{asset_id}")
        except HomeboxNotFoundError:
            return None
        items = (data or {}).get("items") or []
        return items[0] if items else None

    async def get_maintenance(self, status: str = "both") -> list[dict[str, Any]]:
        return await self._request("GET", "/maintenance", params={"status": status}) or []

    async def export_csv(self) -> str:
        return await self._request("GET", "/entities/export", text=True)

    async def lookup_barcode(self, barcode: str) -> list[dict[str, Any]]:
        return (
            await self._request("GET", "/products/search-from-barcode", params={"data": barcode})
            or []
        )

    # --- write ------------------------------------------------------------

    async def patch_item(self, item_id: str, **changes: Any) -> dict[str, Any]:
        """PATCH quantity / parentId / tagIds / entityTypeId."""
        return await self._request("PATCH", f"/entities/{item_id}", json={"id": item_id, **changes})

    async def update_item(
        self, item_id: str, changes: dict[str, Any], current: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Full update that preserves all fields not being changed."""
        if current is None:
            current = await self.get_item(item_id)
        payload = build_update_payload(current)
        payload.update(changes)
        return await self._request("PUT", f"/entities/{item_id}", json=payload)

    async def create_item(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/entities", json=payload)

    async def create_tag(self, name: str) -> dict[str, Any]:
        return await self._request("POST", "/tags", json={"name": name})

    async def create_maintenance(self, item_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", f"/entities/{item_id}/maintenance", json=payload)

    async def update_maintenance(self, entry_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("PUT", f"/maintenance/{entry_id}", json=payload)

    async def delete_maintenance(self, entry_id: str) -> None:
        await self._request("DELETE", f"/maintenance/{entry_id}")


def build_update_payload(current: dict[str, Any]) -> dict[str, Any]:
    """Convert a repo.EntityOut into a repo.EntityUpdate body."""
    payload = {k: current.get(k) for k in _UPDATE_FIELDS if k in current}
    payload["id"] = current["id"]
    if parent := current.get("parent"):
        payload["parentId"] = parent.get("id")
    if entity_type := current.get("entityType"):
        payload["entityTypeId"] = entity_type.get("id")
    payload["tagIds"] = [t["id"] for t in current.get("tags") or []]
    payload["fields"] = [
        {
            k: f.get(k)
            for k in (
                "id",
                "name",
                "type",
                "textValue",
                "numberValue",
                "booleanValue",
                "timeValue",
            )
            if k in f
        }
        for f in current.get("fields") or []
    ]
    return payload
