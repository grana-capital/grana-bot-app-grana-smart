"""Connected banks: who takes part in Open Finance, and asking for fresh data. Quota, wait and reason of a refusal belong to the account."""
import re
from datetime import datetime, timedelta, timezone
from typing import Annotated

from grana_kit import AppError
from pydantic import Field

from .core import NoAnswer, app, refused, request, tool
from .money import plain

ITEMS = {"saldos": "account-balance", "transacoes": "account-transactions",
         "limites_cartao": "creditcard-limits", "transacoes_cartao": "creditcard-transactions"}
_NICKNAMES = {"bb": "banco do brasil", "nu": "nubank", "cef": "caixa", "caixa economica federal": "caixa",
              "mercadopago": "mercado pago", "btg pactual": "btg"}
_EMPTY = {"banco", "conta", "minha", "meu", "do", "da", "de", "o", "a", "s", "sa", "app", "pf", "pj", "cartao"}


def _bank(s) -> str:
    n = re.sub(r"[^a-z0-9]+", " ", plain(s)).strip()
    return _NICKNAMES.get(n, n)


@tool
@app.answers
def instituicao_no_open_finance(nome: Annotated[str, Field(min_length=1)]) -> dict:
    """Confere se uma instituição (banco, corretora, fintech, carteira) participa do Open Finance, pela lista de
    participantes do Grana Smart. Use antes de oferecer a conexão quando não tiver certeza: fora do Open Finance,
    procure uma API pública da instituição (skill conexoes)."""
    words = [t for t in _bank(nome).split() if t not in _EMPTY] or _bank(nome).split()
    if not words:
        raise AppError("missing", "Diga o nome da instituição.")
    st, banks = request("GET", "/financial-data/participants")
    if st != 200 or not isinstance(banks, list):
        raise AppError("unreachable", "Não consegui consultar a lista do Open Finance agora.")
    found = [b["tradeName"] for b in banks if (b or {}).get("tradeName")
             and all(any(p.startswith(t) for p in re.sub(r"[^a-z0-9]+", " ", plain(b["tradeName"])).split()) for t in words)]
    return {"no_open_finance": bool(found), "parecidos": found[:8], "total_participantes": len(banks)}


def _brasilia(iso) -> str:
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return ""
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).astimezone(timezone(timedelta(hours=-3))).strftime("%d/%m/%Y %H:%M")


def _connected() -> list:
    st, d = request("GET", "/financial-data/sync")
    if st != 200 or not isinstance(d, dict):
        raise AppError("unreachable", "Não consegui consultar a situação dos bancos agora.")
    return [c for c in d.get("consents") or [] if isinstance(c, dict)]


def _quota() -> dict:
    """{bank: {item: {usadas, limite, restam, pode_pedir_agora, pode_de_novo_em?}}}. Could not read = {}."""
    try:
        st, d = request("GET", "/financial-data/sync/usage")
    except NoAnswer:
        return {}
    if st != 200 or not isinstance(d, dict):
        return {}
    names, out = {v: k for k, v in ITEMS.items()}, {}
    for c in d.get("consents") or []:
        items = out[str(c.get("consentExternalId")).lower()] = {}
        for u in c.get("usage") or []:
            if u.get("action") not in names:
                continue
            used, limit = int(u.get("used") or 0), int(u.get("limit") or 0)
            try:      # with no wait, the account answers the time of the reading itself
                wait = datetime.fromisoformat(str(u.get("nextAllowedAt")).replace("Z", "+00:00")) > datetime.now(timezone.utc)
            except (ValueError, TypeError):
                wait = used >= limit
            items[names[u["action"]]] = {"usadas": used, "limite": limit, "restam": max(limit - used, 0), "pode_pedir_agora": not wait,
                                         **({"pode_de_novo_em": _brasilia(u.get("nextAllowedAt"))} if wait else {})}
    return out


@tool
@app.answers
def atualizar_dados_bancos(itens: list[str] | None = None, bancos: list[str] | None = None) -> dict:
    """Pede aos bancos conectados (Open Finance) os dados mais recentes da conta do usuário. Só lê; não move dinheiro.
    `itens`: saldos, transacoes, limites_cartao, transacoes_cartao. Peça só o que o usuário quer: sem `itens`,
    atualiza saldos; "atualiza tudo" = os quatro. `bancos`: nomes (ex.: ["Nubank"]); sem isso, todos.
    Use quando o usuário pedir para atualizar ou disser que o saldo está desatualizado; se ele pediu, faça direto.
    NÃO use a cada pergunta de saldo nem em lembrete repetido: há limite por mês e intervalo mínimo por banco.
    O pedido só COMEÇA a atualização: leva de 1 a mais de 20 minutos. Não diga que já atualizou, não fique esperando
    e não repita o pedido; confira com situacao_da_atualizacao quando ele voltar a perguntar.
    Se vier recusado, diga o motivo e o horário em `pode_de_novo_em` (já em horário de Brasília)."""
    asked = list(dict.fromkeys(plain(i).replace(" ", "_") for i in (itens or ["saldos"])))
    if wrong := [i for i in asked if i not in ITEMS]:
        raise AppError("invalid", f"Item desconhecido: {', '.join(wrong)}.", itens_validos=list(ITEMS))
    try:
        names = {str(c.get("consentExternalId")).lower(): c.get("name") or "" for c in _connected()}
    except AppError as e:
        if bancos or e.code == "not_connected":
            raise
        names = {}
    body: dict = {"taskActions": [ITEMS[i] for i in asked]}
    if bancos:
        ids, missing = [], []
        for b in bancos:
            want = _bank(b)
            exact = [i for i, n in names.items() if want and _bank(n) == want]
            got = exact or [i for i, n in names.items() if want and set(want.split()) <= set(_bank(n).split())]
            ids += got
            if not got:
                missing.append(b)
        if missing:
            raise AppError("not_found", f"Nada foi pedido. Banco não encontrado entre os conectados: {', '.join(missing)}.",
                           conectados=sorted(set(names.values())))
        body["consentExternalIds"] = list(dict.fromkeys(ids))
    try:
        st, d = request("POST", "/financial-data/sync", body=body)
    except NoAnswer:      # it may have arrived, and asking again would spend the quota
        raise NoAnswer("Não tive resposta. O pedido pode ter sido aceito: confira com situacao_da_atualizacao antes de pedir de novo.") from None
    d = d if isinstance(d, dict) else {}
    e = d["errorInfo"] if isinstance(d.get("errorInfo"), dict) else d
    started, no = [], []
    for c in e.get("consents") or []:
        name = names.get(str(c.get("consentExternalId")).lower()) or "banco conectado"
        if c.get("accepted"):
            started.append(name)
        else:
            no.append({"banco": name, "motivo": c.get("message") or "", "pode_de_novo_em": _brasilia(c.get("nextAllowedAt"))})
    if st in (200, 201, 202):
        return {"ok": bool(started), "itens": asked, "iniciados": started, "recusados": no,
                "aviso": "Atualização em andamento; pode levar de 1 a mais de 20 minutos." if started else "Nenhum banco aceitou o pedido."}
    if st in (409, 429):
        msg = e.get("message")
        return {"ok": False, "motivo": (msg[0] if isinstance(msg, list) and msg else msg) or "O pedido foi recusado.",
                **({"pode_de_novo_em": _brasilia(e["nextAllowedAt"])} if e.get("nextAllowedAt") else {}), **({"recusados": no} if no else {})}
    raise refused(st, d)


@tool
@app.answers
def situacao_da_atualizacao() -> dict:
    """Situação dos dados de cada banco conectado: se está atualizando agora, se a última leitura falhou, e a hora
    da última consulta que deu certo em cada conta e cartão, com o saldo (horário de Brasília). Traz também, em
    `limite`, quantas atualizações pedidas já foram usadas no mês, quantas restam e quando dá para pedir de novo,
    por banco e tipo de dado. Consultar não gasta o limite. Use para "já atualizou?", "de quando é esse saldo?",
    "quantas atualizações ainda tenho?" e depois de atualizar_dados_bancos.
    Só diga que atualizou se a hora da consulta for posterior ao pedido.
    O limite conta os pedidos daqui e do botão Atualizar do app, zera na virada do mês e não inclui as
    atualizações automáticas. Se os bancos estiverem iguais, resuma em uma frase; não some os bancos."""
    banks, quota = _connected(), _quota()
    out: dict = {"total_bancos": len(banks), "bancos": []}      # counted here: the model gets it wrong
    for c in banks:
        out["bancos"].append({"banco": c.get("name") or "", "atualizando": bool(c.get("updating")), "falhou": bool(c.get("failed")),
                              **({"comecou_em": _brasilia(c["startedAt"])} if c.get("startedAt") else {}),
                              "limite": quota.get(str(c.get("consentExternalId")).lower(), {})})
    if banks and not quota:
        out["aviso_limite"] = "Não consegui consultar o limite de atualizações agora."
    try:
        st, d = request("GET", "/dashboard")
    except NoAnswer:
        st, d = 0, None
    if st != 200 or not isinstance(d, dict):
        return {**out, "aviso": "Não consegui ler os saldos e a hora da última consulta agora."}
    for group, key, value, label in (("contas", "bankAccounts", "balance", "saldo"), ("cartoes", "creditCards", "amountUsed", "limite_usado")):
        out[group] = [{"nome": x.get("name"), "descricao": x.get("description"), label: x.get(value), "consultado_em": _brasilia(x.get("syncedAt"))}
                      for x in (d.get(key) or {}).get("items") or [] if isinstance(x, dict)]
    return out
