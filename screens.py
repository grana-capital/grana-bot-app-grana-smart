"""What the account pages read, in the format they use."""
import base64
import hashlib
import json
import os
import re
import time
import urllib.parse
import urllib.request

from .core import NoAnswer, app, request


def _gs_req(method, path, body):
    """(status, answer); 0 when nothing came back. An expired access is a refusal the page understands."""
    try:
        return request(method, path, None, body)
    except NoAnswer:
        return 0, {}


def _gs_get(path, params):
    try:
        return request("GET", path, params)
    except NoAnswer:
        return 0, {}


def _gs_post(path, body):
    return _gs_req("POST", path, body)


TZ_BR = -3 * 3600   # Brasília, sem horário de verão


_RE_DATA = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _p_data(v, padrao: str) -> str:
    v = str(v or padrao)
    if not _RE_DATA.match(v):
        raise ValueError("data no formato AAAA-MM-DD")
    return v


def _p_int(v, padrao: int, mn: int, mx: int) -> int:
    try:
        n = int(v if v is not None else padrao)
    except (TypeError, ValueError):
        raise ValueError("número inválido")
    return max(mn, min(mx, n))


PERIODOS = {"CURRENT_MONTH": "Mês atual", "LAST_MONTH": "Mês passado", "TWO_MONTHS_AGO": "Há 2 meses",
            "THREE_MONTHS_AGO": "Há 3 meses", "LAST_7_DAYS": "Últimos 7 dias", "LAST_30_DAYS": "Últimos 30 dias",
            "LAST_6_MONTHS": "Últimos 6 meses", "LAST_12_MONTHS": "Últimos 12 meses", "ALL_HISTORY": "Todo o histórico"}


TX_ORDEM = {"recentes": ("datetime", "desc"), "antigas": ("datetime", "asc"),
            "maior": ("amount", "desc"), "menor": ("amount", "asc"),
            "certeza_maior": ("categorization_score", "desc"), "certeza_menor": ("categorization_score", "asc"),
            "az": ("description", "asc"), "za": ("description", "desc")}


def _periodo(p: dict, agora: float | None = None) -> dict:
    """{periodo, rotulo, de, ate (AAAA-MM-DD), from/to (ISO UTC), fator (orçamento mensal × fator)}."""
    import calendar
    import datetime as dt
    hoje = (dt.datetime.utcfromtimestamp((agora or time.time()) + TZ_BR)).date()

    def menos_meses(d, k):
        y, m = d.year, d.month - k
        while m < 1:
            y, m = y - 1, m + 12
        return dt.date(y, m, min(d.day, calendar.monthrange(y, m)[1]))
    per = str(p.get("periodo") or "CURRENT_MONTH").upper()
    if p.get("de") or p.get("ate"):
        per = "CUSTOM"
        de = dt.date.fromisoformat(_p_data(p.get("de"), hoje.replace(day=1).isoformat()))
        ate = dt.date.fromisoformat(_p_data(p.get("ate"), hoje.isoformat()))
        if de > ate:
            raise ValueError("a data inicial vem depois da final")
    elif per in ("CURRENT_MONTH", "LAST_MONTH", "TWO_MONTHS_AGO", "THREE_MONTHS_AGO"):
        k = ("CURRENT_MONTH", "LAST_MONTH", "TWO_MONTHS_AGO", "THREE_MONTHS_AGO").index(per)
        m0 = menos_meses(hoje.replace(day=1), k)
        de, ate = m0, min(hoje, m0.replace(day=calendar.monthrange(m0.year, m0.month)[1]))
    elif per in ("LAST_7_DAYS", "LAST_30_DAYS"):
        de, ate = hoje - dt.timedelta(days=7 if per == "LAST_7_DAYS" else 30), hoje
    elif per in ("LAST_6_MONTHS", "LAST_12_MONTHS"):
        de, ate = menos_meses(hoje, 6 if per == "LAST_6_MONTHS" else 12), hoje
    elif per == "ALL_HISTORY":
        de, ate = None, hoje
    else:
        raise ValueError(f"período desconhecido; use um de: {', '.join(PERIODOS)} ou de/ate")
    iso = lambda d, h: (dt.datetime(d.year, d.month, d.day, *h) - dt.timedelta(seconds=TZ_BR)).strftime("%Y-%m-%dT%H:%M:%S.") + ("999Z" if h[0] == 23 else "000Z")
    if per in ("CURRENT_MONTH", "LAST_MONTH", "TWO_MONTHS_AGO", "THREE_MONTHS_AGO"):
        fator = 1
    elif per in ("LAST_6_MONTHS", "LAST_12_MONTHS"):
        fator = 6 if per == "LAST_6_MONTHS" else 12
    elif per == "ALL_HISTORY":
        fator = None
    else:
        fator = round(max((ate - de).days, 1) / 30, 4)
    rot = PERIODOS.get(per) or f"{de.strftime('%d/%m/%Y')} a {ate.strftime('%d/%m/%Y')}"
    return {"periodo": per, "rotulo": rot, "de": de.isoformat() if de else None, "ate": ate.isoformat(),
            "from": iso(de, (0, 0, 0)) if de else None, "to": iso(ate, (23, 59, 59)), "fator": fator}


def _fonte_categorias(p: dict) -> tuple[int, dict]:
    P = _periodo(p)
    q = {"to": P["to"], **({"from": P["from"]} if P["from"] else {})}
    s, d = _gs_get("/categories/stats", q)
    if s != 200:
        return s, d
    cats = []
    for c in d.get("categories") or []:
        st = c.get("stats") or {}
        cats.append({"nome": c.get("name") or "", "emoji": c.get("emoji") or "", "descricao": c.get("description") or "",
                     "direcao": c.get("direction") or "", "valor": round(st.get("amount") or 0, 2),
                     "n": st.get("transactions") or 0, "orcamento": c.get("budget") if (c.get("budget") or 0) > 0 else None,
                     # acréscimos para o menu ⋯ (editar, orçamento, mover, excluir), como o CategoryMenu do site
                     "id": c.get("_id") or "", "outros": c.get("kind") == "MISCELLANEOUS",
                     "n_total": (c.get("statsGlobal") or {}).get("transactions") or 0,
                     "valor_total": round((c.get("statsGlobal") or {}).get("amount") or 0, 2)})
    rev = (d.get("categorization") or {}).get("reviewProgress") or {}
    return 200, {**{k: P[k] for k in ("periodo", "rotulo", "de", "ate", "fator")}, "categorias": cats,
                 "sem_categoria": d.get("uncategorized") or 0, "orcamento_max": d.get("maxBudget") or 0,
                 "revisao": {"maiores": rev.get("largestAmount"), "recentes": rev.get("mostRecent"), "todas": rev.get("all")}}


def _tx_item(t: dict) -> dict:
    """Transação do core (/categories/transactions, /similar, /review) no formato das abas.
    Campos novos só se acrescentam: abas personalizadas já leem os antigos."""
    c, cn = t.get("categorization") or {}, t.get("connection") or {}
    conta = cn.get("brandName") or (cn.get("bank") or {}).get("tradeName") or (cn.get("description") or "").split("|")[0]
    return {"id": t.get("_id"), "data": t.get("datetime") or "", "descricao": t.get("description") or "",
            "contraparte": t.get("counterpartyName") or "", "valor": t.get("amount") or 0,
            "categoria": c.get("category") or "", "status": c.get("statusGroup") or "",
            "conta": str(conta).strip(), "cartao": t.get("sourceType") == "CREDIT_CARD",
            "manual": bool(t.get("manual")), "oculta": bool(t.get("hidden")), "comentario": t.get("comment") or "",
            "propria": bool(t.get("isSelfTransfer")),
            # edição (réplica do Grana Smart): certeza, sugestões, etiquetas, conta por extenso, ajuste de saldo
            "score": c.get("score"), "status_bruto": c.get("status") or "",
            "sugestoes": [{"categoria": r.get("category") or "", "score": r.get("score") or 0}
                          for r in (c.get("recommendations") or []) if r.get("category")],
            "tags": [str(x) for x in (t.get("tags") or [])], "conta_desc": cn.get("description") or "",
            "conta_id": cn.get("id") or "", "ajuste": bool(t.get("manual")) and bool(t.get("isSelfTransfer"))}


TX_STATUS = ("PENDING", "REVIEWED", "NOT_CATEGORIZED", "CATEGORIZING")


_RE_OID = re.compile(r"^[0-9a-f]{24}$")


def _tx_conexoes(d: dict) -> list:
    """Contas, cartões e contas manuais do /dashboard no formato do filtro 'Conta ou cartão' do site."""
    tipos = {"CHECKING": "CC", "SAVING": "Poup.", "INVESTMENT": "Invest."}
    out = [{"id": x.get("id"), "nome": x.get("name") or "", "detalhe": tipos.get(x.get("kind"), ""), "grupo": "contas"}
           for x in (d.get("bankAccounts") or {}).get("items") or []]
    for x in (d.get("creditCards") or {}).get("items") or []:
        fim = (x.get("lastDigits") or [None])[-1] if isinstance(x.get("lastDigits"), list) else x.get("lastDigits")
        fim = str(fim or "").strip()       # o core já manda "**** 6817" ou "Múltiplos cartões"
        det = fim if (not fim or "*" in fim or not fim.isdigit()) else f"**** {fim}"
        out.append({"id": x.get("id"), "nome": x.get("name") or "", "detalhe": det, "grupo": "cartoes"})
    out += [{"id": x.get("id"), "nome": x.get("name") or "", "detalhe": "", "emoji": x.get("emoji") or "", "grupo": "manuais"}
            for x in (d.get("manualAccounts") or {}).get("items") or []]
    return [x for x in out if x["id"]]


def _fonte_transacoes(p: dict) -> tuple[int, dict]:
    from concurrent.futures import ThreadPoolExecutor
    P = _periodo(p)
    f: dict = {"visibility": "all", "datetime": {"to": P["to"], **({"from": P["from"]} if P["from"] else {})}}
    if p.get("texto"):
        f["search"] = str(p["texto"])[:80]
    if p.get("categoria"):
        f["category"] = str(p["categoria"])[:80]
    if p.get("direcao") in ("DEBIT", "CREDIT"):
        f["direction"] = p["direcao"]
    if p.get("status") in TX_STATUS:
        f["statusGroup"] = p["status"]
    ids = [x for x in str(p.get("conexoes") or "").split(",") if _RE_OID.match(x)][:50]
    if ids:
        f["connections"] = ids
    amt = {}
    for k, ck in (("valor_min", "min"), ("valor_max", "max")):
        if p.get(k) not in (None, ""):
            try:
                amt[ck] = round(abs(float(p[k])), 2)
            except (TypeError, ValueError):
                raise ValueError("valor inválido")
    if amt:
        f["amount"] = amt     # o core compara pelo valor sem sinal, como no site
    campo, sentido = TX_ORDEM.get(str(p.get("ordem") or "recentes"), TX_ORDEM["recentes"])
    por = _p_int(p.get("por_pagina"), 25, 10, 100)
    corpo = {"filter": f, "sort": {"field": campo, "direction": sentido}, "resultsPerPage": por,
             "page": _p_int(p.get("pagina"), 1, 1, 1000)}
    extras = bool(p.get("extras"))     # conexões e etiquetas: a tela pede só na 1ª carga
    with ThreadPoolExecutor(4) as ex:
        ft = ex.submit(_gs_post, "/categories/transactions", corpo)
        fc = ex.submit(_gs_get, "/categories", {})
        fd = ex.submit(_gs_get, "/dashboard", {}) if extras else None
        fg = ex.submit(_gs_get, "/categories/tags", {}) if extras else None
        (s, d), (sc, dc) = ft.result(), fc.result()
        sd, dd = fd.result() if fd else (0, {})
        sg, dg = fg.result() if fg else (0, {})
    if s not in (200, 201):
        return s, d
    cats = dc if sc == 200 and isinstance(dc, list) else []
    itens = [_tx_item(t) for t in d.get("transactions") or []]
    pg = d.get("pagination") or {}
    cz = d.get("categorization") or {}
    out = {**{k: P[k] for k in ("periodo", "rotulo", "de", "ate")}, "itens": itens,
           "pagina": pg.get("currentPage") or 1, "paginas": pg.get("totalPages") or 1,
           "total": pg.get("totalItems") or len(itens), "por_pagina": pg.get("itemsPerPage") or por,
           "categorias": sorted(({"nome": c.get("name") or "", "emoji": c.get("emoji") or "", "direcao": c.get("direction") or "",
                                  "outros": c.get("kind") == "MISCELLANEOUS"}
                                 for c in cats), key=lambda x: x["nome"].lower()),
           "sem_categoria": d.get("uncategorized") or 0,
           "janela": {"desde": cz.get("windowSince"),
                      "opcoes": [{"rotulo": o.get("label") or "", "desde": o.get("since"), "n": o.get("transactions") or 0}
                                 for o in cz.get("windowExpansion") or [] if o.get("since")]}}
    if extras:
        out["conexoes"] = _tx_conexoes(dd) if sd == 200 and isinstance(dd, dict) else []
        out["etiquetas"] = [str(x) for x in (dg.get("userTags") or [])] if sg == 200 and isinstance(dg, dict) else []
    return 200, out


RITMO_SEM_CAT = "Sem categoria"


def _ritmo_tx(d) -> list:
    return [{"id": str(t.get("id") or ""), "data": t.get("datetime") or "", "titulo": t.get("title") or "",
             "categoria": t.get("category") or RITMO_SEM_CAT, "emoji": t.get("emoji") or "🏷️",
             "valor": t.get("amount") or 0, "oculta": bool(t.get("hidden"))}
            for t in ((d or {}).get("transactions") or []) if isinstance(t, dict)]


def _fonte_ritmo(p: dict) -> tuple[int, dict]:
    from concurrent.futures import ThreadPoolExecutor
    off = -abs(_p_int(p.get("mes"), 0, -6, 6))     # aceita 3 ou -3 = três meses atrás
    tx = str(p.get("tx", "1")) not in ("0", "")
    chamadas = {"serie": ("/dashboard/spending-series", {"monthOffset": off}),
                "prefs": ("/dashboard/preferences", {}), "cats": ("/categories", {})}
    if str(p.get("texto", "1")) not in ("0", ""):    # o resumo escrito leva ~1,5 s; o Painel já traz o do mês atual
        chamadas["texto"] = ("/dashboard/spending-series/summary", {"monthOffset": off})
    if tx:
        chamadas.update({"tx": ("/dashboard/spending-transactions", {"monthOffset": off}),
                         "tx_ant": ("/dashboard/spending-transactions", {"monthOffset": off - 1})})
    with ThreadPoolExecutor(len(chamadas)) as ex:
        fut = {k: ex.submit(_gs_get, a, b) for k, (a, b) in chamadas.items()}
        R_ = {k: f.result() for k, f in fut.items()}
    s, serie = R_["serie"]
    if s != 200:
        return s, serie
    ok = lambda k: R_[k][0] == 200 and isinstance(R_[k][1], (dict, list))
    out = {"mes": off,
           "serie": {k: serie.get(k) for k in ("daysInMonth", "today", "thisMonth", "lastMonth", "accumulatedSpend",
                                               "lastMonthSamePeriod", "lastMonthTotal", "variation")},
           "texto": ((R_["texto"][1] or {}).get("summary") or "") if "texto" in R_ and ok("texto") else None,
           "excluidas": [x for x in ((R_["prefs"][1] or {}).get("spendingExcludedCategories") or []) if isinstance(x, str)]
           if ok("prefs") else [],
           "categorias": sorted(({"nome": c.get("name") or "", "emoji": c.get("emoji") or "", "direcao": c.get("direction") or ""}
                                 for c in R_["cats"][1] if isinstance(c, dict) and c.get("name")),
                                key=lambda c: c["nome"].lower()) if ok("cats") and isinstance(R_["cats"][1], list) else [],
           "erros": [k for k in ("texto", "prefs", "cats", "tx", "tx_ant") if k in R_ and not ok(k)]}
    if tx:
        out["tx"] = _ritmo_tx(R_["tx"][1]) if ok("tx") else None
        out["tx_ant"] = _ritmo_tx(R_["tx_ant"][1]) if ok("tx_ant") else None
    return 200, out


def _extrato_tx(L) -> list:
    return [{"data": t.get("datetime") or "", "titulo": t.get("title") or "", "desc": t.get("description") or "",
             "valor": t.get("value") or 0, "tags": [str(x) for x in (t.get("tags") or []) if x][:6],
             "oculta": bool(t.get("hidden"))} for t in (L or []) if isinstance(t, dict)]


def _fonte_extrato(p: dict) -> tuple[int, dict]:
    from concurrent.futures import ThreadPoolExecutor
    tipo = str(p.get("tipo") or "conta")
    if tipo not in ("conta", "cartao"):
        raise ValueError("tipo inválido")
    i = str(p.get("id") or "")
    if i and not _RE_OID.fullmatch(i):
        raise ValueError("id inválido")
    pag = _p_int(p.get("pagina"), 1, 1, 1000)
    base, q = ("/dashboard/account" if tipo == "conta" else "/dashboard/creditcard"), ({"id": i} if i else {})
    chamadas = {"passado": (base + "/transactions", {"limit": 15, "page": pag, **q})}
    if pag == 1:
        chamadas["futuro"] = (base + "/future-transactions", q)
    with ThreadPoolExecutor(len(chamadas)) as ex:
        fut = {k: ex.submit(_gs_get, a, b) for k, (a, b) in chamadas.items()}
        R_ = {k: f.result() for k, f in fut.items()}
    s, d = R_["passado"]
    if s != 200 or not isinstance(d, dict):
        return s or 503, {}
    out = {"tipo": tipo, "id": i, "pagina": pag, "paginas": int(d.get("totalPages") or 0),
           "passado": _extrato_tx(d.get("transactions"))}
    if "futuro" in R_:
        sf, df = R_["futuro"]
        out["futuro"] = _extrato_tx((df or {}).get("transactions")) if sf == 200 and isinstance(df, dict) else None
    return 200, out


OF_LOGO: dict = {}            # url -> (ts, data_url | "")


OF_LOGO_MAX = 150_000         # bytes; maior que isso fica com a inicial do banco. Medido em 18/12/2026 nos 192 logos


OF_LOGO_TTL = 24 * 3600


OF_LOGO_RESERVA = {"bancointer.com.br": "inter.svg", "inter.co": "inter.svg"}   # domínio do logo → arquivo


OF_LOGO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logos")


def _of_logo_reserva(url: str) -> str:
    try:
        host = (urllib.parse.urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return ""
    for dom, arq in OF_LOGO_RESERVA.items():
        if host == dom or host.endswith("." + dom):
            try:
                with open(os.path.join(OF_LOGO_DIR, arq), "rb") as f:
                    return "data:image/svg+xml;base64," + base64.b64encode(f.read()).decode()
            except OSError:
                return ""
    return ""


OF_CAT = {"ACCOUNT": "contas", "CREDIT_CARD": "cartoes", "INVESTMENT": "investimentos"}


def _of_logo_baixar(url: str) -> str:
    agora = time.time()
    c = OF_LOGO.get(url)
    if c and agora - c[0] < OF_LOGO_TTL:
        return c[1]
    out = ""
    if isinstance(url, str) and url.startswith("https://") and len(url) < 600:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; GranaSmart)",
                                                       "Accept": "image/svg+xml,image/png,image/webp,image/*"})
            with urllib.request.urlopen(req, timeout=6) as r:
                tipo = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                b = r.read(OF_LOGO_MAX + 1)
            if tipo in ("image/svg+xml", "image/png", "image/jpeg", "image/webp", "image/gif") and 0 < len(b) <= OF_LOGO_MAX:
                out = f"data:{tipo};base64," + base64.b64encode(b).decode()
        except Exception:
            out = ""
    if not out:
        out = _of_logo_reserva(url)
    OF_LOGO[url] = (agora, out)
    return out


def _of_logos(urls) -> dict:
    from concurrent.futures import ThreadPoolExecutor
    U = [u for u in dict.fromkeys(urls) if u]
    with ThreadPoolExecutor(min(16, max(1, len(U)))) as ex:
        return dict(zip(U, ex.map(_of_logo_baixar, U)))


OF_IMPORTA_MAX_S = int(os.environ.get("OF_IMPORTA_MAX_S", "1800"))   # passou disso, mostra o que já chegou


def _of_vindo(c: dict) -> bool:
    return isinstance(c, dict) and c.get("status") == "AUTHORISED" and c.get("onboardingStatus") in (None, "", "IN_PROGRESS")


def _of_importacao(cons, sync: tuple[int, object], conexoes: dict | None = None) -> dict | None:
    """O banco que ainda está importando, ou None: {nome, logo_url, desde, primeira, demorou}.
    `primeira`: a pessoa ainda não tem transação nenhuma além das que este banco está trazendo. Aí as abas ficam com os
    dados fictícios até o core dizer que terminou: ele só copia as compras no fim, e antes disso o total sai pela metade.
    `demorou`: passou de OF_IMPORTA_MAX_S, ou o core parou de trabalhar nele sem terminar. Aí vale o que já chegou."""
    V = [c for c in cons if _of_vindo(c)] if isinstance(cons, list) else []
    if not V:
        return None
    if conexoes is None:
        s, conexoes = _gs_get("/user/connections", {})
        conexoes = conexoes if s == 200 and isinstance(conexoes, dict) else {}
    vindo = {str(c.get("externalId") or "") for c in V}
    L = [(x or {}).get("connection") or {} for x in conexoes.get("connections") or []
         if (x or {}).get("category") in ("ACCOUNT", "CREDIT_CARD")]
    ids = [c["id"] for c in L if c.get("id") and str(c.get("consentExternalId") or "") in vindo]
    com_conta = {str(c.get("consentExternalId") or "") for c in L}

    def rodando(sy) -> dict | None:
        if sy[0] != 200 or not isinstance(sy[1], dict):
            return None
        return {str(c.get("consentExternalId") or ""): str(c.get("startedAt") or "")
                for c in sy[1].get("consents") or [] if isinstance(c, dict) and c.get("updating")}

    def parado(c, r) -> bool:   # sem conta ainda = o core nem começou; só com conta dá para dizer que parou
        e = str(c.get("externalId") or "")
        return r is not None and e in com_conta and e not in r

    r = rodando(sync)
    if any(parado(c, r) for c in V):   # entre duas etapas o core diz "parado" por um instante: confere de novo
        time.sleep(1.5)
        r = rodando(_gs_get("/financial-data/sync", {}))
    limite = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - OF_IMPORTA_MAX_S))
    desde = lambda c: (r or {}).get(str(c.get("externalId") or ""), "")
    vivos = [c for c in V if not parado(c, r) and not (desde(c) and desde(c) < limite)]
    c = (vivos or V)[0]
    b = c.get("bank") or {}
    out = {"nome": b.get("tradeName") or b.get("name") or "", "logo_url": b.get("avatar") or "", "desde": desde(c),
           "primeira": False, "demorou": not vivos}
    if vivos:
        def total(f: dict) -> int:
            s, d = _gs_post("/categories/transactions", {
                "filter": {"visibility": "all", "datetime": {"to": "2100-01-01T00:00:00.000Z"}, **f},
                "sort": {"field": "datetime", "direction": "desc"}, "resultsPerPage": 10, "page": 1})
            if s not in (200, 201):
                raise RuntimeError(f"transações {s}")
            return int((d.get("pagination") or {}).get("totalItems") or 0)
        try:   # o total antes do que está vindo: o que chegar entre as duas leituras não passa por dado antigo
            todas = total({})
            out["primeira"] = todas - (total({"connections": ids}) if ids and todas else 0) <= 0
        except Exception as e:   # sem saber, ninguém que já tem dados pode vê-los trocados por fictícios
            app.log(event="of_importacao_erro", motivo=type(e).__name__, detalhe=str(e)[:80])
    return out


def _fonte_openfinance(p: dict) -> tuple[int, dict]:
    """Bancos conectados (por instituição, com contas/cartões/investimentos e status) e, com bancos=1, a lista
    de instituições do Open Finance para conectar mais uma."""
    from concurrent.futures import ThreadPoolExecutor
    chamadas = {"conexoes": "/user/connections", "consents": "/financial-data/user-consents", "manuais": "/accounts/manual"}
    if p.get("importacao"):
        chamadas["sync"] = "/financial-data/sync"
    if str(p.get("bancos", "0")) not in ("0", ""):
        chamadas["bancos"] = "/financial-data/participants"
    with ThreadPoolExecutor(len(chamadas)) as ex:
        fut = {k: ex.submit(_gs_get, v, {}) for k, v in chamadas.items()}
        R_ = {k: f.result() for k, f in fut.items()}
    s, cx = R_["conexoes"]
    if s != 200 or not isinstance(cx, dict):
        return s or 503, {}
    sc, cons = R_["consents"]
    cons = cons if sc == 200 and isinstance(cons, list) else []
    por_consent = {c.get("externalId"): c for c in cons if isinstance(c, dict)}
    grupos: dict = {}
    for it in cx.get("connections") or []:
        c = (it or {}).get("connection") or {}
        if not c.get("id"):
            continue
        ext = c.get("consentExternalId") or ""
        cs = por_consent.get(ext) or {}
        banco = cs.get("bank") or {}
        chave = ext or c["id"]
        g = grupos.setdefault(chave, {"consent": ext, "banco_id": banco.get("id") or "",
                                      "nome": banco.get("tradeName") or banco.get("name") or c.get("name") or "",
                                      "logo_url": banco.get("avatar") or c.get("avatar") or "",
                                      "status": cs.get("status") or "", "sincronizando": False, "itens": []})
        g["itens"].append({"id": c["id"], "tipo": OF_CAT.get(it.get("category"), "outros"), "nome": c.get("name") or "",
                           "descricao": c.get("description") or "", "logo_url": c.get("avatar") or ""})
    for g in grupos.values():   # mesma regra do site (utils/connections.ts isConsentSyncing)
        cs = por_consent.get(g["consent"]) or {}
        g["sincronizando"] = _of_vindo(cs)
    # consentimento autorizado que ainda não trouxe contas (acabou de conectar): aparece como "importando". Terminado
    # (SUCCEEDED/FAILED) e sem contas = removido pelo usuário ou sem nada importável: não aparece.
    for ext, cs in por_consent.items():
        if ext and ext not in grupos and _of_vindo(cs):
            b = cs.get("bank") or {}
            grupos[ext] = {"consent": ext, "banco_id": b.get("id") or "", "nome": b.get("tradeName") or b.get("name") or "",
                           "logo_url": b.get("avatar") or "", "status": "AUTHORISED", "sincronizando": True, "itens": []}
    bancos = []
    if "bancos" in R_ and R_["bancos"][0] == 200 and isinstance(R_["bancos"][1], list):
        bancos = [{"id": b.get("id"), "nome": b.get("tradeName") or "", "logo_url": b.get("avatar") or "",
                   "frequente": bool(b.get("frequentlyUsed")), "fora": bool(b.get("isOutage"))}
                  for b in R_["bancos"][1] if isinstance(b, dict) and b.get("id") and b.get("tradeName")]
    logos = _of_logos([g["logo_url"] for g in grupos.values()] + [i["logo_url"] for g in grupos.values() for i in g["itens"]]
                      + [b["logo_url"] for b in bancos])
    for g in grupos.values():
        g["logo"] = logos.get(g.pop("logo_url"), "")
        for i in g["itens"]:
            i["logo"] = logos.get(i.pop("logo_url"), "")
    for b in bancos:
        b["logo"] = logos.get(b.pop("logo_url"), "")
    L = sorted(grupos.values(), key=lambda g: (not g["itens"], g["nome"].lower()))
    cont = {k: sum(1 for g in L for i in g["itens"] if i["tipo"] == k) for k in ("contas", "cartoes", "investimentos")}
    sm, dm = R_["manuais"]
    out = {"bancos_conectados": L, "contagem": cont, "erros": ([] if sc == 200 else ["consents"]) + ([] if sm == 200 else ["manuais"]),
           "contas_manuais": [_cm_conta(c) for c in dm if isinstance(c, dict)] if sm == 200 and isinstance(dm, list) else None}
    if "bancos" in R_:
        out["bancos"] = bancos
    if "sync" in R_:
        imp = _of_importacao(cons, R_["sync"], cx)
        if imp:
            u = imp.pop("logo_url")
            imp["logo"] = _of_logos([u]).get(u, "")
        out["importacao"] = imp
    return 200, out


def _fonte_of_status(p: dict) -> tuple[int, dict]:
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(2) as ex:
        fd, fs = ex.submit(_gs_get, "/dashboard", {}), ex.submit(_gs_get, "/financial-data/sync", {})
        sd, dd = fd.result()
        sy = fs.result()
    if sd != 200 and sy[0] != 200:
        return sd or 503, {}
    return 200, _of_status(dd if sd == 200 else None, sy)


def _of_status(dash: dict | None, sync: tuple[int, object]) -> dict:
    """Bloco `of` do painel: {consultado_em, estado ok|atualizando|erro, iniciado_em, falhas[{nome, consultado_em}],
    reconectar[]}. `reconectar` fica vazio: o core ainda não informa banco que caiu (os vencidos saem da lista)."""
    dash = dash if isinstance(dash, dict) else {}
    out = {"consultado_em": dash.get("syncedAt") or "", "estado": "ok", "iniciado_em": "", "falhas": [], "reconectar": [],
           "status_ok": False}
    s, d = sync
    if s != 200 or not isinstance(d, dict):
        return out
    out["status_ok"] = True
    C = [c for c in d.get("consents") or [] if isinstance(c, dict)]
    rodando = sorted(str(c.get("startedAt") or "") for c in C if c.get("updating"))
    if rodando:
        out["estado"], out["iniciado_em"] = "atualizando", rodando[0]
    # hora da última consulta de cada banco = o syncedAt mais recente dos itens dele (mesmo nome que o /dashboard mostra)
    por_banco: dict = {}
    for k in ("bankAccounts", "creditCards"):
        for x in (dash.get(k) or {}).get("items") or []:
            n, t = x.get("name") or "", x.get("syncedAt") or ""
            if n and t > por_banco.get(n, ""):
                por_banco[n] = t
    vistos = set()
    for c in C:
        n = c.get("name") or ""
        if c.get("failed") and n not in vistos:
            vistos.add(n)
            out["falhas"].append({"nome": n, "consultado_em": por_banco.get(n, "")})
    if C and not rodando and len(vistos) == len({c.get("name") for c in C}):
        out["estado"] = "erro"
    return out


def _cm_conta(c: dict) -> dict:
    return {"id": str(c.get("id") or ""), "nome": c.get("name") or "", "emoji": c.get("emoji") or "💵",
            "saldo": c.get("balance") or 0, "saldo_inicial": c.get("initialBalance") or 0, "padrao": bool(c.get("isDefault"))}


INI_EXCLUIDAS = {"Transferências Próprias", "Investimentos"}


INI_TOP = 4


def _ini_intervalos(agora: float) -> dict:
    """Mês corrente e o mesmo período do mês anterior, em horário de Brasília, como ISO UTC."""
    import calendar
    br = time.gmtime(agora + TZ_BR)
    a, m, d = br.tm_year, br.tm_mon, br.tm_mday
    pa, pm = (a, m - 1) if m > 1 else (a - 1, 12)
    dprev = min(d, calendar.monthrange(pa, pm)[1])
    iso = lambda y, mo, dd, h, mi, s, ms: f"{y:04d}-{mo:02d}-{dd:02d}T{h:02d}:{mi:02d}:{s:02d}.{ms:03d}Z"

    def fim(y, mo, dd):   # 23:59:59.999 BRT = dia seguinte 02:59:59.999 UTC
        t = calendar.timegm((y, mo, dd, 23, 59, 59)) - TZ_BR
        g = time.gmtime(t)
        return iso(g.tm_year, g.tm_mon, g.tm_mday, g.tm_hour, g.tm_min, g.tm_sec, 999)
    return {"atual": (iso(a, m, 1, 3, 0, 0, 0), fim(a, m, d)),
            "anterior": (iso(pa, pm, 1, 3, 0, 0, 0), fim(pa, pm, dprev)),
            "mes": f"{a:04d}-{m:02d}", "dia": d}


def _ini_contas(d: dict) -> dict:
    def it(x, **extra):   # logo_url vira chave em out["logos"] no app_inicio (data URL: o iframe não tem rede)
        return {"nome": x.get("name") or "", "desc": x.get("description") or "", "logo_url": x.get("avatar") or "",
                "id": str(x.get("id") or ""), "atualizado": x.get("updatedAt") or "", "consultado": x.get("syncedAt") or "",
                **extra}
    banc = (d.get("bankAccounts") or {})
    man = (d.get("manualAccounts") or {})
    car = (d.get("creditCards") or {})
    inv = (d.get("investments") or {})
    B = [it(x, saldo=x.get("balance") or 0, tipo=x.get("kind") or "") for x in banc.get("items") or []]
    M = [{"nome": x.get("name") or "", "desc": "conta manual", "saldo": x.get("balance") or 0, "manual": True,
          "id": str(x.get("id") or ""), "emoji": x.get("emoji") or ""}
         for x in man.get("items") or []]
    C = [it(x, usado=x.get("amountUsed") or 0, limite=x.get("limitHard") or x.get("limitSoft") or 0,
            apelido=x.get("productAlias") or "", disponivel=x.get("amountAvailable") or 0,
            ilimitado=bool(x.get("hasUnlimitedCredit")), final=x.get("lastDigits") or "") for x in car.get("items") or []]
    I = [it(x, saldo=x.get("balance") or 0) for x in inv.get("items") or []]
    return {
        "nome": (d.get("socialName") or "").split(" ")[0].capitalize(),
        "contas": {"total": round(sum(x["saldo"] for x in B + M), 2), "itens": B + M,
                   "proxima": banc.get("nextUpdateAt")},
        "cartoes": {"total": round(sum(x["usado"] for x in C), 2), "itens": C, "proxima": car.get("nextUpdateAt")},
        "investimentos": {"total": round(sum(x["saldo"] for x in I), 2), "itens": I, "proxima": inv.get("nextUpdateAt")},
        "conectado": bool(B or C or I),
    }


def _ini_categorias(atual: dict, anterior) -> dict:
    def gastos(stats):
        out = {}
        for c in (stats or {}).get("categories") or []:
            if c.get("direction") == "DEBIT" and c.get("name") not in INI_EXCLUIDAS:
                out[c["name"]] = (abs((c.get("stats") or {}).get("amount") or 0), c)
        return out
    G, P = gastos(atual), (gastos(anterior) if anterior is not None else None)
    lin = sorted(((v, c) for v, c in G.values() if v > 0), key=lambda x: -x[0])
    orc = [c for v, c in G.values() if (c.get("budget") or 0) > 0]
    def row(v, c):
        return {"nome": c.get("name"), "emoji": c.get("emoji") or "", "valor": round(v, 2),
                "orcamento": c.get("budget") or None,
                "antes": None if P is None else round(P.get(c.get("name"), (0, None))[0], 2)}
    return {"top": [row(v, c) for v, c in lin[:INI_TOP]], "n": len(lin),
            "estouradas": sum(1 for c in orc if G[c["name"]][0] > c["budget"]),
            "com_orcamento": len(orc), "sem_categoria": (atual or {}).get("uncategorized")}


def _ini_parcelas(d: dict) -> dict:
    planos: dict = {}
    for mes in d.get("months") or []:
        for x in mes.get("installments") or []:
            p = planos.get(x.get("key"))
            if not p:
                planos[x.get("key")] = {"nome": x.get("label") or "", "cartao": x.get("card") or "",
                                       "valor": x.get("amount") or 0, "atual": x.get("current") or 0,
                                       "total": x.get("count") or 0, "fim": mes.get("month")}
            elif (mes.get("month") or "") > (p["fim"] or ""):
                p["fim"] = mes.get("month")
    P = sorted(planos.values(), key=lambda p: -(p["valor"] * (p["total"] - p["atual"] + 1)))
    return {"meses": [{"mes": m.get("month"), "total": round(m.get("total") or 0, 2)} for m in d.get("months") or []],
            "ativos": d.get("activeInstallments") or 0, "cartoes": d.get("cards") or 0,
            "pendente": round(d.get("totalPending") or 0, 2), "fim": d.get("endMonth"),
            "planos": P[:40]}


def app_inicio() -> dict:
    """Painel inicial com os dados do Grana Smart do usuário. Cada bloco falha sozinho."""
    from concurrent.futures import ThreadPoolExecutor
    it = _ini_intervalos(time.time())
    chamadas = {
        "dash": ("/dashboard", {}),
        "ritmo": ("/dashboard/spending-series", {"monthOffset": 0}),
        "ritmo_txt": ("/dashboard/spending-series/summary", {"monthOffset": 0}),
        "cats": ("/categories/stats", {"from": it["atual"][0], "to": it["atual"][1]}),
        "cats_ant": ("/categories/stats", {"from": it["anterior"][0], "to": it["anterior"][1]}),
        "insights": ("/insights/latest", {"limit": 3}),
        "parc": ("/dashboard/installments", {}),
        "parc_txt": ("/dashboard/installments/summary", {}),
        "of_sync": ("/financial-data/sync", {}),
        "consents": ("/financial-data/user-consents", {}),
    }
    t0 = time.time()
    with ThreadPoolExecutor(len(chamadas)) as ex:
        fut = {k: ex.submit(_gs_get, p, q) for k, (p, q) in chamadas.items()}
        R_ = {k: f.result() for k, f in fut.items()}
    st = {k: s for k, (s, _) in R_.items()}
    ok = lambda k: R_[k][0] == 200
    if st["dash"] in (401, 403):
        app.log(event="app_inicio_erro", http=st["dash"])
        return {"conectado": False, "motivo": "expirou"}
    out: dict = {"conectado": True, "mes": it["mes"], "dia": it["dia"], "erros": []}
    try:
        out["of"] = _of_status(R_["dash"][1] if ok("dash") else None, R_["of_sync"])
    except Exception as e:
        app.log(event="app_inicio_parse", parte="of", motivo=type(e).__name__)
    try:   # o banco que ainda está importando: a tela decide entre os dados fictícios e os que já chegaram
        imp = _of_importacao(R_["consents"][1] if ok("consents") else None, R_["of_sync"])
        if imp:
            app.log(event="of_importacao", **{k: imp[k] for k in ("desde", "primeira", "demorou")})
            u = imp.pop("logo_url")
            imp["logo"] = _of_logos([u]).get(u, "")
        out["importacao"] = imp
    except Exception as e:
        app.log(event="app_inicio_parse", parte="importacao", motivo=type(e).__name__)
    try:
        out.update(_ini_contas(R_["dash"][1]) if ok("dash") else {})
        if not ok("dash"):
            out["erros"].append("contas")
    except Exception as e:
        out["erros"].append("contas"); app.log(event="app_inicio_parse", parte="contas", motivo=type(e).__name__)
    try:
        if ok("ritmo"):
            r = R_["ritmo"][1]
            out["ritmo"] = {k: r.get(k) for k in ("daysInMonth", "today", "thisMonth", "lastMonth", "accumulatedSpend",
                                                  "lastMonthSamePeriod", "lastMonthTotal", "variation")}
            out["ritmo"]["texto"] = (R_["ritmo_txt"][1] or {}).get("summary") if ok("ritmo_txt") else ""
        else:
            out["erros"].append("ritmo")
    except Exception as e:
        out["erros"].append("ritmo"); app.log(event="app_inicio_parse", parte="ritmo", motivo=type(e).__name__)
    try:
        if ok("cats"):
            out["categorias"] = _ini_categorias(R_["cats"][1], R_["cats_ant"][1] if ok("cats_ant") else None)
        else:
            out["erros"].append("categorias")
    except Exception as e:
        out["erros"].append("categorias"); app.log(event="app_inicio_parse", parte="categorias", motivo=type(e).__name__)
    try:
        if ok("insights"):
            d = R_["insights"][1] or {}
            out["insights"] = {"status": d.get("status"),
                               "itens": [{"titulo": c.get("headline") or "", "texto": c.get("detail") or "",
                                          "quando": c.get("createdAt")} for c in (d.get("cards") or [])
                                         if c.get("classification", "SHOW") == "SHOW"][:3]}
        else:
            out["erros"].append("insights")
    except Exception as e:
        out["erros"].append("insights"); app.log(event="app_inicio_parse", parte="insights", motivo=type(e).__name__)
    try:
        if ok("parc"):
            out["parcelas"] = _ini_parcelas(R_["parc"][1] or {})
            out["parcelas"]["texto"] = (R_["parc_txt"][1] or {}).get("summary") if ok("parc_txt") else ""
        else:
            out["erros"].append("parcelas")
    except Exception as e:
        out["erros"].append("parcelas"); app.log(event="app_inicio_parse", parte="parcelas", motivo=type(e).__name__)
    try:   # logos dos bancos nos cards de saldo (como o BalanceCard do site): data URL, uma vez por logo
        its = [i for k in ("contas", "cartoes", "investimentos") for i in (out.get(k) or {}).get("itens") or []]
        L = _of_logos([i.get("logo_url") for i in its])
        chave = {u: hashlib.sha1(u.encode()).hexdigest()[:10] for u, v in L.items() if v}
        out["logos"] = {chave[u]: L[u] for u in chave}
        for i in its:
            i["logo"] = chave.get(i.pop("logo_url", ""), "")
    except Exception as e:
        out["logos"] = {}; app.log(event="app_inicio_parse", parte="logos", motivo=type(e).__name__)
    ruins = {k: s for k, s in st.items() if s != 200}
    app.log(event="app_inicio", s=round(time.time() - t0, 2), **({"falhas": ruins} if ruins else {}))
    return out
