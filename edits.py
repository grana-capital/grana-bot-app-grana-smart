"""What the account pages change: categories, comments, tags, budgets. Nothing here moves money."""
import json
import re
import time
from pathlib import Path

import grana_kit

from .core import app
from .screens import _RE_OID, _gs_get, _gs_post, _gs_req, _tx_item


TX_TAG_MAX = 120


TX_COMENT_MAX = 100


TX_CAT_ERROS = {"Category name already used": "Já existe uma categoria com esse nome.",
                "Maximum number of categories reached": "Você atingiu o limite de categorias. Exclua uma para criar outra."}


def _tx_ids(v, mx: int) -> list:
    ids = [str(x) for x in (v if isinstance(v, list) else [])]
    if not ids or len(ids) > mx or not all(_RE_OID.match(x) for x in ids):
        raise ValueError(f"lista de transações inválida (1 a {mx})")
    return list(dict.fromkeys(ids))


def _tx_tag_ok(tag: str) -> str:
    t = (tag or "").strip()
    if not t:
        raise ValueError("A etiqueta não pode ser vazia.")
    if len(t) > TX_TAG_MAX:
        raise ValueError(f"A etiqueta deve ter no máximo {TX_TAG_MAX} caracteres.")
    if not all(ch.isalnum() or ch in " _&#@$*-" for ch in t):
        raise ValueError("A etiqueta pode ter só letras, números, espaço e os símbolos _ & # @ $ * -.")
    return t


OF_SYNC_ACOES = ["account-balance", "account-transactions", "creditcard-limits", "creditcard-transactions"]   # USER_SYNC_ACTIONS


def of_atualizar() -> tuple[int, dict, int]:
    """Gatilho do usuário no core. Aceito (todos ou parte dos bancos) → ok; todos recusados → motivo e horário do core."""
    s, d = _gs_req("POST", "/financial-data/sync", {"taskActions": OF_SYNC_ACOES})
    d = d if isinstance(d, dict) else {}
    if s in (200, 201, 202):
        C = [c for c in d.get("consents") or [] if isinstance(c, dict)]
        return 200, {"iniciado_em": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                     "aceitos": sum(1 for c in C if c.get("accepted")), "recusados": sum(1 for c in C if not c.get("accepted"))}, len(C)
    e = d.get("errorInfo") if isinstance(d.get("errorInfo"), dict) else d   # o core às vezes embrulha o corpo do erro
    msg = e.get("message")
    msg = (msg[0] if isinstance(msg, list) and msg else msg) if msg else ""
    out = {"erro": str(msg or "")[:300], "codigo": str(e.get("code") or "")[:40]}
    if e.get("nextAllowedAt"):
        out["pode_de_novo_em"] = str(e["nextAllowedAt"])[:40]
    return s, out, 0


def cat_acao(acao: str, p: dict) -> tuple[int, dict, int]:
    """Menu ⋯ da aba Categorias (CategoryMenu/BudgetModal/MoveTransactions do site). Devolve (http do core, saída, n).
    Ids conferidos contra as categorias do próprio usuário antes de chamar o core."""
    sc, cats = _gs_get("/categories", {})
    if sc != 200 or not isinstance(cats, list):
        return sc or 503, {"erro": "Não consegui ler suas categorias agora."}, 0
    por_id = {c.get("_id"): c for c in cats if c.get("_id")}

    def cat(k: str) -> dict:
        v = str(p.get(k) or "")
        if not _RE_OID.match(v) or v not in por_id:
            raise ValueError("categoria inválida")
        return por_id[v]

    def erro(d, padrao):
        m = ((d.get("errorInfo") or {}).get("message") or d.get("message")) if isinstance(d, dict) else None
        m = m[0] if isinstance(m, list) else m
        return {"erro": TX_CAT_ERROS.get(m or "", padrao)}

    if acao == "cat_editar":
        c = cat("id")
        nome = str(p.get("nome") or "").strip()
        nome = nome[:1].upper() + nome[1:]
        desc = str(p.get("descricao") or "").strip()
        direcao = str(p.get("direcao") or "")
        if c.get("kind") == "MISCELLANEOUS":
            raise ValueError("Esta é uma categoria especial e não pode ser editada.")
        if not 0 < len(nome) <= 50 or not 0 < len(desc) <= 200 or direcao not in ("DEBIT", "CREDIT", "BIDIRECTIONAL"):
            raise ValueError("Nome (1 a 50), descrição (1 a 200) e tipo de transação são obrigatórios.")
        antes = c.get("name") or ""      # o nome de antes, para o ícone guardado acompanhar a troca
        s, d = _gs_req("PATCH", f"/categories/{c['_id']}", {"name": nome, "description": desc, "direction": direcao,
                                                          "uncategorize": bool(p.get("descategorizar"))})
        return s, ({"antes": antes, "nome": nome} if s in (200, 201, 204) else erro(d, "Houve um erro ao editar a categoria. Tente novamente mais tarde.")), 1
    if acao == "cat_orcamento":
        itens = p.get("itens") if isinstance(p.get("itens"), list) else []
        if not 0 < len(itens) <= 80:
            raise ValueError("lista de orçamentos inválida (1 a 80)")
        corpo = []
        for it in itens:
            if not isinstance(it, dict):
                raise ValueError("orçamento inválido")
            c = por_id.get(str(it.get("id") or ""))
            v = it.get("valor")
            if not c or isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 10_000_000:
                raise ValueError("orçamento inválido (categoria sua, valor de 0 a 10 milhões)")
            corpo.append({"categoryId": c["_id"], "budget": round(float(v), 2)})
        s, d = _gs_post("/categories/budgets", {"budgets": corpo})
        return s, ({} if s in (200, 201, 204) else {"erro": "Houve um erro ao salvar os orçamentos. Tente novamente mais tarde."}), len(corpo)
    if acao == "cat_mover":
        de, para = cat("de"), cat("para")
        if de["_id"] == para["_id"]:
            raise ValueError("escolha outra categoria")
        s, d = _gs_req("PATCH", f"/categories/{de['_id']}/move-transactions/{para['_id']}", None)
        return s, ({} if s in (200, 201, 204) else {"erro": "Houve um erro ao mover as transações. Tente novamente mais tarde."}), 1
    if acao == "cat_excluir":
        c = cat("id")
        if c.get("kind") == "MISCELLANEOUS":
            raise ValueError("Esta é uma categoria especial e não pode ser removida.")
        corpo = {}
        if p.get("mover_para"):
            m = cat("mover_para")
            if m["_id"] == c["_id"]:
                raise ValueError("escolha outra categoria")
            corpo["moveTo"] = m["_id"]
        apagada = c.get("name") or ""
        s, d = _gs_req("DELETE", f"/categories/{c['_id']}", corpo)
        return s, ({"apagada": apagada} if s in (200, 201, 204) else {"erro": "Ocorreu um erro ao remover a categoria. Por favor, tente novamente."}), 1
    raise ValueError("ação desconhecida")


ICONS = grana_kit.Store(app.data / "icons.json")      # {category name: icon}
ICON_LIST = json.loads((Path(__file__).parent / "icons.json").read_text("utf-8"))      # [[name, label]]


def icon_ok(ic) -> bool:
    return isinstance(ic, str) and (ic == "sem-categoria" or any(n == ic for n, _ in ICON_LIST))


def _bring_icons() -> bool:
    """Once: the icons chosen when Grana Bot kept them. False while they could not be read, and then nothing is written over them."""
    if ICONS.path.exists():
        return True
    try:
        old = grana_kit.account("grana.categorias").get("icones") or {}
    except (OSError, ValueError, RuntimeError, KeyError) as e:
        app.log(event="icons_not_brought", reason=type(e).__name__)
        return False
    ICONS.update(lambda d: [d.setdefault(k, v) for k, v in old.items()] and None)
    return True


def icons() -> dict:
    """What the person's categories use. A file that does not open only costs the chosen icons: the page has its own list."""
    try:
        _bring_icons()
        return {k: v for k, v in ICONS.read().items() if icon_ok(v)}
    except (OSError, ValueError) as e:
        app.log(event="icons_unreadable", reason=type(e).__name__)
        return {}


def icons_change(fn) -> None:
    try:
        if _bring_icons():
            ICONS.update(fn)
    except (OSError, ValueError) as e:      # the category itself is already saved
        app.log(event="icons_not_saved", reason=type(e).__name__)


def _icon_keep(p: dict) -> tuple[int, dict]:
    nome, ic = str(p.get("nome") or "").strip(), p.get("icone")
    if not icon_ok(ic):
        raise ValueError("ícone fora da lista")
    sc, cats = _gs_get("/categories", {})
    if sc != 200 or not isinstance(cats, list):
        return sc or 503, {"erro": "Não consegui ler suas categorias agora."}
    if not any(c.get("name") == nome for c in cats):
        raise ValueError("categoria desconhecida")
    icons_change(lambda d: d.__setitem__(nome, ic))
    return 200, {}


def _category(acao: str, p: dict) -> tuple[int, dict, int]:
    """Edits or removes a category, and its icon follows."""
    s, out, n = cat_acao(acao, p)
    if s in (200, 201, 204) and out.get("antes"):
        antes, nome, ic = out.pop("antes"), out.pop("nome"), p.get("icone")

        def rename(d):
            velho = d.pop(antes, None)
            if ic and icon_ok(ic):
                d[nome] = ic
            elif velho and antes == nome:
                d[nome] = velho
        icons_change(rename)
    elif s in (200, 201, 204) and out.get("apagada"):
        gone = out.pop("apagada")
        icons_change(lambda d: d.pop(gone, None))
    return s, out, n


def _transactions(acao: str, p: dict) -> tuple[int, dict, int]:
    n, s, out = 0, 0, {}
    if acao == "semelhantes":
        ids = _tx_ids(p.get("ids"), 200); n = len(ids)
        s, d = _gs_post("/categories/transactions/similar", {"transactionIds": ids})
        out = {"itens": [_tx_item(t) for t in d]} if isinstance(d, list) else {}
    elif acao == "revisar":
        itens = p.get("itens") if isinstance(p.get("itens"), list) else []
        if not itens or len(itens) > 200:
            raise ValueError("lista de transações inválida (1 a 200)")
        sc, cats = _gs_get("/categories", {})
        nomes = {c.get("name") for c in cats} if sc == 200 and isinstance(cats, list) else set()
        corpo = []
        for it in itens:
            if not isinstance(it, dict) or not _RE_OID.match(str(it.get("id") or "")):
                raise ValueError("transação inválida")
            cat = str(it.get("categoria") or "")
            if nomes and cat not in nomes:
                raise ValueError(f"categoria desconhecida: {cat[:40]}")
            x = {"id": it["id"], "category": cat}
            if isinstance(it.get("score"), (int, float)):
                x["score"] = it["score"]
            corpo.append(x)
        n = len(corpo)
        s, d = _gs_post("/categories/transactions/review", {"transactions": corpo})
        out = {"semelhantes": [_tx_item(t) for t in d] if isinstance(d, list) else []}
    elif acao == "ocultar":
        ids = _tx_ids(p.get("ids"), 100); n = len(ids)
        s, _ = _gs_req("PATCH", "/transactions/hide" if p.get("ocultar", True) else "/transactions/unhide", {"ids": ids})
    elif acao == "comentar":
        tid = str(p.get("id") or "")
        if not _RE_OID.match(tid):
            raise ValueError("transação inválida")
        txt = str(p.get("texto") or "").strip()
        if len(txt) > TX_COMENT_MAX:
            raise ValueError(f"observação com no máximo {TX_COMENT_MAX} caracteres")
        n = 1
        s, _ = _gs_req("PATCH", "/transactions/comment", {"id": tid, "comment": txt})
    elif acao == "etiqueta":
        ids = _tx_ids(p.get("ids"), 200); n = len(ids)
        tag = _tx_tag_ok(str(p.get("tag") or ""))
        rem = bool(p.get("remover"))
        s, d = _gs_post("/categories/tags", {"transactionIds": ids, "tags": {"include": [] if rem else [tag],
                                                                             "remove": [tag] if rem else []}})
        if s in (200, 201):
            out = {"tag": tag if rem else ((d.get("include") or [tag])[0] if isinstance(d, dict) else tag)}
            sg, dg = _gs_get("/categories/tags", {})
            out["etiquetas"] = [str(x) for x in (dg.get("userTags") or [])] if sg == 200 and isinstance(dg, dict) else None
        elif isinstance(d, dict):
            m = (d.get("errorInfo") or {}).get("message") or d.get("message")
            out = {"erro": (m[0] if isinstance(m, list) else m) or "Não consegui mexer na etiqueta agora."}
    elif acao == "excluir_manuais":
        ids = _tx_ids(p.get("ids"), 150); n = len(ids)
        apagadas = 0
        for i in range(0, len(ids), 60):    # o site manda em lotes de 60
            s, d = _gs_req("DELETE", "/transactions/manual", {"ids": ids[i:i + 60]})
            if s not in (200, 201, 204):
                break
            apagadas += (d.get("deleted") or 0) if isinstance(d, dict) else 0
        out = {"apagadas": apagadas}
    elif acao == "criar_categoria":
        nome = str(p.get("nome") or "").strip()
        nome = nome[:1].upper() + nome[1:]
        direcao = str(p.get("direcao") or "DEBIT")
        if not nome or len(nome) > 50 or direcao not in ("DEBIT", "CREDIT", "BIDIRECTIONAL"):
            raise ValueError("nome de 1 a 50 caracteres e direção DEBIT, CREDIT ou BIDIRECTIONAL")
        desc = str(p.get("descricao") or "").strip()[:200]    # o que a pessoa contou na pergunta "O que entra nela?"
        if not desc:
            sd, desc = _gs_get("/categories/description", {"name": nome, "direction": direcao})
            desc = (desc if sd == 200 and isinstance(desc, str) and desc.strip() else nome).strip()[:200]
        n = 1
        s, d = _gs_req("POST", "/categories", {"name": nome, "description": desc, "direction": direcao})
        if s in (200, 201):
            sc, cats = _gs_get("/categories", {})
            cat = next((c for c in cats if c.get("name") == nome), None) if sc == 200 and isinstance(cats, list) else None
            out = {"categoria": {"nome": (cat or {}).get("name") or nome, "emoji": (cat or {}).get("emoji") or "",
                                 "direcao": (cat or {}).get("direction") or direcao}}
            if p.get("icone"):
                icons_change(lambda I: I.__setitem__(out["categoria"]["nome"], p["icone"]) if icon_ok(p["icone"]) else None)
        else:
            m = ((d.get("errorInfo") or {}).get("message") if isinstance(d, dict) else None) or ""
            m = m[0] if isinstance(m, list) else m
            out = {"erro": TX_CAT_ERROS.get(m, "Não consegui criar a categoria agora.")}
    elif acao == "categorizar_desde":
        desde = str(p.get("desde") or "")
        if not re.match(r"^\d{4}-\d{2}-\d{2}", desde):
            raise ValueError("data inválida")
        s, _ = _gs_post("/categories/categorize-since", {"since": desde[:40]})
    elif acao == "conta_manual":     # trocar lançamentos manuais de conta manual (como no site)
        ids = _tx_ids(p.get("ids"), 60); n = len(ids)
        conta = str(p.get("conta") or "")
        if not _RE_OID.match(conta):
            raise ValueError("conta inválida")
        s, d = _gs_req("PATCH", "/transactions/manual", {"transactions": [{"id": i, "accountId": conta} for i in ids]})
        if s not in (200, 201, 204) and isinstance(d, dict):
            m = (d.get("errorInfo") or {}).get("message")
            out = {"erro": (m[0] if isinstance(m, list) else m) or "Não foi possível alterar a conta."}
    elif acao == "ritmo_excluir":    # categorias fora do Ritmo de gastos (preferência do painel, como no site)
        L = p.get("categorias")
        if not isinstance(L, list) or len(L) > 200 or not all(isinstance(x, str) and 0 < len(x.strip()) <= 120 for x in L):
            raise ValueError("lista de categorias inválida")
        L = list(dict.fromkeys(x.strip() for x in L)); n = len(L)
        s, _ = _gs_req("PUT", "/dashboard/preferences", {"spendingExcludedCategories": L})
        out = {"excluidas": L}
    elif acao == "progresso":
        s, d = _gs_get("/categories/categorization-progress", {})
        out = {"total": (d or {}).get("total") or 0, "faltam": (d or {}).get("remaining") or 0} if isinstance(d, dict) else {}
    return s, out, n


def change(acao: str, p: dict) -> tuple[int, dict]:
    """(status, answer) of one change asked by the page. ValueError: the request itself is wrong, and nothing was sent."""
    t0 = time.time()
    if acao == "of_atualizar":
        s, out, n = of_atualizar()
    elif acao == "cat_icone_guardar":
        n, (s, out) = 1, _icon_keep(p)
    elif acao.startswith("cat_"):
        s, out, n = _category(acao, p)
    else:
        s, out, n = _transactions(acao, p)
    app.log(event="account_change", action=acao, n=n, http=s, s=round(time.time() - t0, 2))      # never the values
    if s in (200, 201, 204):
        return 200, {"ok": True, **out}
    if acao == "of_atualizar" and s in (409, 429) and out.get("erro"):
        return s, out      # refused by the account: the reason and the time came with it
    return 503, {"erro": out.get("erro") or "Não consegui salvar agora. Tente de novo em instantes."}
