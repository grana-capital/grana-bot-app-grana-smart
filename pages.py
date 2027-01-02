"""What the account pages call: each reading and each change, by name."""
import json
import re

import grana_kit

from . import edits, screens
from .core import app, request

EXPIRED = "A conexão com a sua conta expirou: escreva *reconectar* na conversa."
CHANGE = {"review": "revisar", "hide": "ocultar", "comment": "comentar", "tag": "etiqueta", "delete_manual": "excluir_manuais",
          "move_manual": "conta_manual", "categorize_since": "categorizar_desde", "categorize_progress": "progresso",
          "create_category": "criar_categoria", "edit_category": "cat_editar", "delete_category": "cat_excluir",
          "move_category": "cat_mover", "set_budget": "cat_orcamento", "keep_icon": "cat_icone_guardar",
          "leave_out_of_pace": "ritmo_excluir", "update_banks": "of_atualizar"}


def _asked(fn, *args):
    """A refusal in words for who is looking at the page; the tools have their own, written for the bot."""
    try:
        return fn(*args)
    except ValueError as e:
        raise grana_kit.AppError("invalid", str(e)) from None
    except grana_kit.AppError as e:
        raise grana_kit.AppError(e.code, EXPIRED if e.code == "not_connected" else e.message, **e.extra) from None


def _opening(name: str, p: dict) -> bool:
    """Is this what a page asks when it opens? Searches, filters and other pages of the list are not kept."""
    if name == "transactions":
        return str(p.get("pagina", 1)) == "1" and p.keys() <= {"periodo", "pagina", "por_pagina", "extras", "ordem", "status"}
    return {"overview": not p, "pace": str(p.get("mes", 0)) == "0", "categories": p.get("periodo") == "CURRENT_MONTH",
            "banks": not p, "payments": not p}.get(name, False)


def _keep_copy(name: str, p: dict, d: dict) -> None:
    """The last answer, for the page to show while the machine wakes up. The name of the file is the one GB.servico looks for."""
    parts = [f"{k}-{p[k]}" for k in sorted(p)]
    if not _opening(name, p) or not all(re.fullmatch(r"[\w-]+", x, re.A) for x in parts):
        return
    try:
        grana_kit.write_private(app.shared / (".".join([name, *parts]) + ".json"), json.dumps(d, ensure_ascii=False).encode())
    except OSError as e:
        app.log(event="copy_not_kept", reason=type(e).__name__)


def _overview(p: dict) -> tuple[int, dict]:
    d = screens.app_inicio()
    return (200, d) if d.get("conectado") else (401, {})


def _payments(p: dict) -> tuple[int, dict]:
    """Who the person paid through here, and how each Pix ended."""
    st, d = request("GET", "/payments/transfers/history", {"limit": 20})
    if st != 200 or not isinstance(d, dict):
        return (st if st != 200 else 502), {}
    return 200, {
        "conectado": True, "vezes_pago": (d.get("summary") or {}).get("timesPaid", 0),
        "favorecidos": [{"nome": r.get("receiverName") or "—", "vezes": r.get("timesTransferred"), "banco": r.get("lastReceiverBank"),
                         "proprio": bool(r.get("isOwnAccount")), "chave": r.get("receiverPixKey"), "ultima": r.get("lastDate")}
                        for r in (d.get("recipients") or [])[:12]],
        "recentes": [{"data": t.get("date"), "valor": t.get("amount"), "nome": t.get("receiverName") or "—", "status": t.get("status"),
                      "banco": t.get("originBank"), "proprio": bool(t.get("isOwnAccount")), "motivo": t.get("reason")}
                     for t in (d.get("recentTransfers") or [])[:15]]}


READ = {"overview": None, "transactions": screens._fonte_transacoes, "categories": screens._fonte_categorias, "pace": screens._fonte_ritmo,
        "statement": screens._fonte_extrato, "banks": screens._fonte_openfinance, "sync_status": screens._fonte_of_status, "payments": _payments}


def _reading(name, fn):
    def read(**p):
        st, d = _asked(fn or _overview, p)
        if st in (401, 403):
            raise grana_kit.AppError("not_connected", EXPIRED)
        if st != 200:
            raise grana_kit.AppError("unreachable", "Não consegui consultar sua conta agora.")
        if name in ("overview", "transactions", "categories"):
            d = {**d, "icones": edits.icons()}
        _keep_copy(name, p, d)
        return d
    app.service(name)(read)


def _changing(name, action):
    def change(**p):
        st, d = _asked(edits.change, action, p)
        if st != 200:
            raise grana_kit.AppError("refused", d.pop("erro"), **d)
        return d
    app.service(name)(change)


for _n, _f in READ.items():
    _reading(_n, _f)
for _n, _a in CHANGE.items():
    _changing(_n, _a)
