"""Bound indexer tests to the endpoint selected by the user."""
import json
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from tools.usenet_config import newznab_endpoint, newznab_indexers, validate_external_host


def _validate_external_target(target_url):
    parsed = urllib.parse.urlsplit(target_url)
    validate_external_host(parsed.hostname, parsed.port, require_fqdn=True)


class NoIndexerRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Redirect targets must never inherit a saved credential.
        return None


OPENER = urllib.request.build_opener(NoIndexerRedirects())


def endpoint(value):
    return newznab_endpoint(value)


def _fetch_root(url):
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "AIO-Local/1.0", "Accept": "application/xml,text/xml"})
    with OPENER.open(request, timeout=8) as response:
        body = response.read(1048577)
    if len(body) > 1048576 or b"<!DOCTYPE" in body.upper() or b"<!ENTITY" in body.upper():
        raise ValueError("Invalid XML response")
    return ET.fromstring(body)


def _local_tag(element):
    return element.tag.rsplit("}", 1)[-1]


def parse_apilimits(root):
    """Daily API/grab quotas from a Newznab caps document, if published."""
    for element in root.iter():
        if _local_tag(element) != "apilimits":
            continue
        limits = {}
        for key, attr in (("apiLimit", "apimax"), ("grabLimit", "grabmax")):
            try:
                limits[key] = int(element.get(attr))
            except (TypeError, ValueError):
                limits[key] = None
        return limits
    return {"apiLimit": None, "grabLimit": None}


def validate_indexer(settings, key=None, url=None, indexer_id=None):
    try:
        clean_key = key.strip() if isinstance(key, str) else ""
        raw_target = url or settings.get("NZB_INDEXER_URL") or "https://api.althub.co.za"
        if isinstance(raw_target, str) and (not url or not clean_key or clean_key.lower() == "saved"):
            raw_target = urllib.parse.urlunsplit(urllib.parse.urlsplit(raw_target.strip())._replace(query=""))
        target = endpoint(raw_target)
        if not clean_key or clean_key.lower() == "saved":
            rows = newznab_indexers(settings)
            legacy = settings.get("USENET_EXTRA_INDEXERS", [])
            if isinstance(legacy, str):
                legacy = json.loads(legacy) if legacy.strip() else []
            if isinstance(legacy, list):
                rows += legacy
            clean_key = ""
            for row in rows:
                if not isinstance(row, dict):
                    continue
                if indexer_id and str(row.get("id", "")) != str(indexer_id):
                    continue
                try:
                    row_target = endpoint(row.get("url", ""))
                except ValueError:
                    continue
                if row_target != target:
                    continue
                clean_key = row.get("apiKey") or row.get("api_key") or row.get("key") or ""
                if clean_key:
                    break
        if not isinstance(clean_key, str) or not clean_key.strip():
            return {"status": "invalid", "detail": "No saved API key matches this indexer address. Save the address and key together, or enter a key to test."}
        _validate_external_target(target)
    except (ValueError, TypeError):
        return {"status": "invalid", "detail": "Enter a valid public HTTP(S) indexer address without credentials, query parameters or fragments."}
    quoted_key = urllib.parse.quote(clean_key.strip(), safe="")
    host = urllib.parse.urlsplit(target).netloc
    try:
        root = _fetch_root(target + "?t=caps&apikey=" + quoted_key)
    except urllib.error.HTTPError as error:
        if 300 <= error.code < 400:
            return {"status": "rejected", "detail": "Indexer redirected the test. Enter its final API address; saved keys are not forwarded to redirects."}
        return {"status": "rejected", "detail": f"Indexer returned HTTP {error.code}. Check its address and API key."}
    except (OSError, ValueError, ET.ParseError):
        return {"status": "unavailable", "detail": "Could not retrieve valid capabilities from this indexer."}
    tag = _local_tag(root)
    if tag == "error":
        return {"status": "rejected", "detail": "Indexer rejected the capabilities request. Check the saved API key."}
    if tag != "caps":
        return {"status": "rejected", "detail": "Indexer did not return Newznab capabilities XML."}
    limits = parse_apilimits(root)
    # Caps often answer without checking the key; one tiny search proves it.
    try:
        search_root = _fetch_root(target + "?t=search&q=test&limit=1&apikey=" + quoted_key)
    except urllib.error.HTTPError as error:
        if 300 <= error.code < 400:
            return {"status": "rejected", "detail": "Indexer redirected the test. Enter its final API address; saved keys are not forwarded to redirects."}
        return {"status": "rejected", "detail": f"Indexer returned HTTP {error.code} on the search test. Check its address and API key."}
    except (OSError, ValueError, ET.ParseError):
        return {"status": "unavailable", "detail": "Indexer returned capabilities, but the search test could not be completed."}
    search_tag = _local_tag(search_root)
    if search_tag == "error":
        if search_root.get("code") in ("100", "101", "102"):
            return {"status": "rejected", "detail": "Indexer rejected the API key on a search test. Check the saved API key."}
        return {"status": "unavailable", "detail": "Indexer returned capabilities, but the search test reported an error."}
    if search_tag != "rss":
        return {"status": "unavailable", "detail": "Indexer returned capabilities, but the search test did not return search results."}
    detail = f"NZB indexer ({host}) returned capabilities and passed a search test"
    if limits["apiLimit"] is not None:
        detail += f' (daily API limit {limits["apiLimit"]})'
    detail += "."
    return {"status": "valid", "detail": detail, "searchVerified": True, **limits}
