import math
import requests
import time
import logging
from typing import Optional, Dict, Any, List
from config import ZR_AUTH_KEY, ZR_BASE_URL

logger = logging.getLogger(__name__)


_PHENOTYPE_NAMES = {
    "allrounder": "All-Rounder",
    "sprinter": "Sprinter",
    "puncheur": "Puncheur",
    "pursuiter": "Pursuiter",
    "climber": "Climber",
    "tt": "TT",
}


def phenotype_from_payload(data: dict | None) -> str:
    """Rider phenotype as a display name ("All-Rounder", "Sprinter", …); "N/A" when unknown.

    ZwiftRacing's phenotype v4 gives ``{"label": "allRounder", "confidence", "scores", …}``;
    older payloads gave ``{"value": "All-Rounder"}``. Both are read.
    """
    pheno = (data or {}).get("phenotype")
    if not isinstance(pheno, dict):
        return "N/A"
    label = pheno.get("label")
    if isinstance(label, str) and label.strip():
        key = label.strip().replace("-", "").replace("_", "").replace(" ", "").lower()
        return _PHENOTYPE_NAMES.get(key, label.strip())
    value = pheno.get("value")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return "N/A"


class RateLimitError(Exception):
    """Raised when the ZR API returns HTTP 429 Too Many Requests."""
    pass


def _zr_numeric(value) -> float | None:
    if value is None or value == "N/A" or value == "":
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(n):
        return None
    return n


def floor_max30_with_current(current, max30):
    """Store max30 as max(ZR max30, current).

    ZwiftRacing sometimes reports max30 as 0 (or missing) while current is a
    real score. A 30-day max cannot be below the rider's current vELO.
    """
    current_n = _zr_numeric(current)
    max30_n = _zr_numeric(max30)
    if current_n is None:
        return max30
    if max30_n is None or max30_n < current_n:
        return current
    return max30


def zwift_racing_fields_from_payload(zr_json: Dict[str, Any] | None) -> Dict[str, Any]:
    """Parse a ZR rider payload into the fields we persist on users.zwiftRacing."""
    data = zr_json or {}
    if "race" not in data:
        data = data.get("data") or {}
    race = data.get("race") or {}
    current = (race.get("current") or {}).get("rating", "N/A")
    max30 = (race.get("max30") or {}).get("rating", "N/A")
    max90 = (race.get("max90") or {}).get("rating", "N/A")
    if current is None:
        current = "N/A"
    if max30 is None:
        max30 = "N/A"
    if max90 is None:
        max90 = "N/A"
    return {
        "currentRating": current,
        "max30Rating": floor_max30_with_current(current, max30),
        "max90Rating": max90,
        "phenotype": phenotype_from_payload(data),
        **velo2_fields_from_payload(data),
    }


def _name_of(value: Any) -> str | None:
    if isinstance(value, dict):
        name = value.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
    return None


def velo2_fields_from_payload(data: Dict[str, Any] | None) -> Dict[str, Any]:
    """Parse ZR's ``velo`` object (vELO2). Every field is None when absent.

    Shape (verified against the live API):
      velo.race                -> rating (0-1000 scale)
      velo.category            -> {number, name}
      velo.max30.rating        -> highest rating last 30 days
      velo.max30.open          -> {number, name}
      velo.max30.womens        -> {number, name} (female riders only)
    """
    velo = (data or {}).get("velo")
    if not isinstance(velo, dict):
        velo = {}
    category = velo.get("category") if isinstance(velo.get("category"), dict) else {}
    max30 = velo.get("max30") if isinstance(velo.get("max30"), dict) else {}
    number = category.get("number")
    return {
        "velo2Rating": _zr_numeric(velo.get("race")),
        "velo2Category": _name_of(category),
        "velo2CategoryNumber": int(number) if isinstance(number, (int, float)) else None,
        "velo2Max30Rating": _zr_numeric(max30.get("rating")),
        "velo2Max30Category": _name_of(max30.get("open")),
        "velo2WomensCategory": _name_of(max30.get("womens")),
    }


class ZwiftRacingService:
    def __init__(self):
        self.headers = {"Authorization": ZR_AUTH_KEY} if ZR_AUTH_KEY else {}
        self.base_url = ZR_BASE_URL.rstrip('/')

    def _get(self, path: str, retries: int = 3, backoff: float = 1.0) -> Optional[Any]:
        url = f"{self.base_url}{path}"
        for attempt in range(1, retries + 1):
            try:
                resp = requests.get(url, headers=self.headers)
                if resp.ok:
                    return resp.json()
                if resp.status_code == 429:
                    raise RateLimitError(f"Rate limited on GET {url}")
                try:
                    body_preview = resp.text[:200]
                except Exception:
                    body_preview = "<unreadable>"
                logger.warning(
                    f"HTTP {resp.status_code} on GET {url} (attempt {attempt}): {body_preview}"
                )
            except RateLimitError:
                raise
            except Exception as e:
                logger.warning(f"Attempt {attempt} failed for GET {url}: {e}")
            time.sleep(backoff * attempt)
        logger.error(f"All {retries} attempts failed for GET {url}")
        return None

    def _post(self, path: str, body: Any, retries: int = 3, backoff: float = 1.0) -> Optional[Any]:
        url = f"{self.base_url}{path}"
        for attempt in range(1, retries + 1):
            try:
                resp = requests.post(url, json=body, headers=self.headers)
                if resp.ok:
                    return resp.json()
                if resp.status_code == 429:
                    raise RateLimitError(f"Rate limited on POST {url}")
                try:
                    body_preview = resp.text[:200]
                except Exception:
                    body_preview = "<unreadable>"
                logger.warning(
                    f"HTTP {resp.status_code} on POST {url} (attempt {attempt}): {body_preview}"
                )
            except RateLimitError:
                raise
            except Exception as e:
                logger.warning(f"Attempt {attempt} failed for POST {url}: {e}")
            time.sleep(backoff * attempt)
        logger.error(f"All {retries} attempts failed for POST {url}")
        return None

    # --- Riders ---
    # Standard: 5 calls / minute (single), 1 call / 15 minutes (batch)

    def get_rider_data(self, rider_id: str, at_time: int = None) -> Optional[Dict[str, Any]]:
        """GET /public/riders/<riderId> or /public/riders/<riderId>/<time>"""
        if not rider_id:
            return None
        path = f"/public/riders/{rider_id}"
        if at_time:
            path += f"/{at_time}"
        return self._get(path)

    def get_riders_batch(self, rider_ids: List[int], at_time: int = None) -> Optional[Any]:
        """POST /public/riders or /public/riders/<time> — limit 1000 riders."""
        if not rider_ids:
            return None
        path = "/public/riders"
        if at_time:
            path += f"/{at_time}"
        return self._post(path, rider_ids)

    # --- Results ---
    # Standard: 1 call / minute

    def get_results(self, event_id: int) -> Optional[Any]:
        """GET /public/results/<eventId> — ZwiftRacing.app results."""
        return self._get(f"/public/results/{event_id}")

    def get_zp_results(self, event_id: int) -> Optional[Any]:
        """GET /public/zp/<eventId>/results — ZwiftPower results."""
        return self._get(f"/public/zp/{event_id}/results")

    # --- Clubs ---
    # Standard: 1 call / 60 minutes, limited to 1000 results

    def get_club_members(self, club_id: int, after_rider_id: int = None) -> Optional[Any]:
        """GET /public/clubs/<id> or /public/clubs/<id>/<riderId>"""
        path = f"/public/clubs/{club_id}"
        if after_rider_id:
            path += f"/{after_rider_id}"
        return self._get(path)
