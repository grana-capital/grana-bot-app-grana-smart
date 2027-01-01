"""The person's Grana Smart account. Address and access come from Grana Bot on every start."""
import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import grana_kit
from hermes_sdk import Plugin

plugin = Plugin()
app = grana_kit.app(__file__, plugin)
tool = plugin.tool(toolset="granasmart")      # the routines people already have name this group

RECONNECT = ("A conexão com o Grana Smart expirou. Diga ao usuário para escrever *reconectar* aqui na conversa (ele recebe um código do "
             "Grana Smart no WhatsApp e manda de volta), ou entrar de novo pela área logada. Depois é só perguntar de novo.")
_auth: dict = {}
_lock = threading.Lock()


class NoAnswer(grana_kit.AppError):
    """Nothing came back: what was asked may or may not have been done."""

    def __init__(self, message="O Grana Smart não respondeu agora. Tente de novo em instantes."):
        super().__init__("unreachable", message)


def _keep_file(token: str, path: Path = Path(grana_kit.HOME) / ".granasmart_token") -> None:
    """Scripts the bot wrote for the person read this file. Grana Bot creates it; here it only stays fresh."""
    try:
        if path.is_file() and path.read_text("utf-8").strip() != token:
            grana_kit.write_private(path, token.encode())
    except OSError as e:
        app.log(event="access_file", reason=type(e).__name__)


def _access(refused: str = "") -> dict:
    """{base, token}. refused: the token that just got a 401; Grana Bot may already have a newer one."""
    with _lock:
        if not _auth or _auth["token"] == refused:
            try:
                st, r = grana_kit.post("gstoken", {}, timeout=15)
            except (OSError, ValueError):
                raise NoAnswer() from None
            if st != 200:
                raise NoAnswer()
            if not r.get("token") or not r.get("base") or r["token"] == refused:
                _auth.clear()
                raise grana_kit.AppError("not_connected", RECONNECT)
            _auth.update(base=str(r["base"]).rstrip("/"), token=r["token"])
            _keep_file(r["token"])
        return dict(_auth)


def _send(a: dict, method: str, path: str, params, body, timeout: int) -> tuple[int, object]:
    q = urllib.parse.urlencode({k: v for k, v in (params or {}).items() if v is not None})
    req = urllib.request.Request(a["base"] + path + ("?" + q if q else ""), method=method,
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {a['token']}", "Accept": "application/json",
                                          **({} if body is None else {"Content-Type": "application/json"})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            st, raw = r.status, r.read()
    except urllib.error.HTTPError as e:
        st, raw = e.code, e.read()
    text = raw.decode("utf-8", "replace")
    try:
        return st, json.loads(text) if text else {}
    except ValueError:
        return st, text


def request(method: str, path: str, params: dict | None = None, body: object = None, timeout: int = 30) -> tuple[int, object]:
    """(status, answer), as it came. Only a 401 is tried again, once, with a newer token: it means nothing was done."""
    a = _access()
    try:
        st, d = _send(a, method, path, params, body, timeout)
        if st == 401:
            st, d = _send(_access(a["token"]), method, path, params, body, timeout)
    except (OSError, ValueError) as e:
        app.log(event="account_no_answer", reason=type(e).__name__)
        raise NoAnswer() from None
    if st == 401:
        raise grana_kit.AppError("not_connected", RECONNECT)
    return st, d


# Only make the answer heavier for the model.
_HEAVY = {"icon", "icons", "color", "colors", "logo", "image", "avatar", "picture", "url", "attachments", "metadata", "raw", "rawData",
          "logs", "payload", "query", "params", "createdAt", "updatedAt", "deletedAt", "userId", "user_id", "_id", "__v", "hash", "token"}


def slim(o, most: int = 40):
    if isinstance(o, dict):
        d = {k: slim(v, most) for k, v in o.items() if k not in _HEAVY}
        return {"id": str(o["_id"]), **d} if "_id" in o and "id" not in d else d      # the id is what edits the transaction
    if isinstance(o, list):
        return [slim(x, most) for x in o[:most]] + ([{"_omitidos": len(o) - most}] if len(o) > most else [])
    return o


def call(method: str, path: str, params: dict | None = None, body: object = None):
    """The answer, slimmed for the bot. A refusal by the account becomes a readable one."""
    st, d = request(method, path, params, body)
    if st >= 400:
        raise refused(st, d)
    return d[:20000] if isinstance(d, str) else slim(d)


def refused(st: int, d) -> grana_kit.AppError:
    return grana_kit.AppError("refused", f"O Grana Smart recusou (HTTP {st}).",
                              detail=(d if isinstance(d, str) else json.dumps(d, ensure_ascii=False))[:500])
