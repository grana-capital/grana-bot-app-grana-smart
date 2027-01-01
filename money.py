"""Reading and editing the account. Nothing here moves money."""
import re
import unicodedata
from typing import Annotated, Any

from grana_kit import AppError
from pydantic import BaseModel, Field

from .core import app, call, refused, request, tool

Day = Annotated[str, Field(description="AAAA-MM-DD", pattern=r"^\d{4}-\d{2}-\d{2}$")]
Ids = Annotated[list[str], Field(description="campo `id` de buscar_transacoes", min_length=1)]


def plain(s) -> str:
    """Lower case, no accents, single spaces."""
    return " ".join(unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower().split())


@tool
@app.answers
def resumo_financeiro() -> object:
    """Painel do usuário: saldos, cartões, gastos do mês e destaques."""
    return call("GET", "/dashboard")


@tool
@app.answers
def gastos_do_mes(meses_atras: Annotated[int, Field(description="0 é o mês atual", ge=0)] = 0) -> object:
    """Lista as transações de gasto de um mês (meses_atras=0 é o atual). Use para detalhar/itens,
    não para o total do mês."""
    return call("GET", "/dashboard/spending-transactions", {"monthOffset": meses_atras})


@tool
@app.answers
def total_de_gastos_do_mes() -> object:
    """FONTE OFICIAL do total gasto no mês corrente, com comparação ao mês anterior.
    Use SEMPRE esta ferramenta para perguntas de "quanto gastei". Nunca some valores você mesmo."""
    return call("GET", "/dashboard/spending-series/summary")


@tool
@app.answers
def gastos_por_categoria(de: Day, ate: Day) -> object:
    """Totais por categoria entre duas datas (YYYY-MM-DD).
    Serve para ranking de categorias. A soma destes valores NÃO fecha com o total oficial do mês:
    para o total, use total_de_gastos_do_mes."""
    return call("GET", "/categories/stats", {"from": de, "to": ate})


@tool
@app.answers
def buscar_transacoes(de: Day, ate: Day, texto: str | None = None, categoria: str | None = None, direcao: str | None = None,
                      pagina: int = 1, por_pagina: int = 50, incluir_ocultas: bool = False) -> object:
    """Busca transações entre duas datas (YYYY-MM-DD). Opcional: texto, id de categoria, direcao DEBIT/CREDIT,
    incluir_ocultas (para achar o que foi ocultado). Cada uma traz `id` (para editar), `comment` e `hidden`."""
    f: dict = {"datetime": {"from": de, "to": ate}}      # without a period the account answers 500
    if incluir_ocultas:
        f["visibility"] = "all"
    f.update({k: v for k, v in (("search", texto), ("category", categoria), ("direction", direcao)) if v})
    return call("POST", "/categories/transactions", body={"filter": f, "page": pagina, "resultsPerPage": min(por_pagina, 200)})


@tool
@app.answers
def parcelas_futuras() -> object:
    """Parcelamentos em aberto e resumo do que vence nos próximos meses."""
    return call("GET", "/dashboard/installments/summary")


@tool
@app.answers
def lancamentos_futuros_cartao() -> object:
    """Lançamentos futuros dos cartões de crédito."""
    return call("GET", "/dashboard/creditcard/future-transactions")


@tool
@app.answers
def historico_de_saldo() -> object:
    """Histórico de saldo das contas conectadas."""
    return call("GET", "/financial-data/balances/history")


@tool
@app.answers
def contas_conectadas() -> object:
    """Bancos e cartões conectados via Open Finance e status do consentimento."""
    return call("GET", "/financial-data/user-consents")


@tool
@app.answers
def investimentos(filtro: dict[str, Any] | None = None, limite: int = 100) -> object:
    """Posição de investimentos (QueryInvestmentsRequestDto do core)."""
    return call("POST", "/investments/query", body={"filter": filtro or {}, "limit": limite})


@tool
@app.answers
def categorias() -> object:
    """Categorias do usuário com orçamentos."""
    return call("GET", "/categories")


@tool
@app.answers
def automacoes() -> object:
    """Automações ativas do usuário no Grana Smart."""
    return call("GET", "/automations")


@tool
@app.answers
def retrospectiva(ano: int) -> object:
    """Retrospectiva financeira do ano (se já gerada)."""
    return call("GET", f"/recap/{ano}")


# -- editing, with the same routes as the Grana Smart app ---------------------------------------------------
def _changed(d, nothing: str):
    if isinstance(d, dict) and "modifiedCount" in d:
        return {"ok": True, "alteradas": d["modifiedCount"]} if d["modifiedCount"] else {"alteradas": 0, "aviso": nothing}
    return d


def _clean(ids: list[str], most: int) -> list[str]:
    out = [x.strip() for x in ids if x.strip()][:most]
    if not out:
        raise AppError("missing", "Informe ids.")
    return out


@tool
@app.answers
def comentar_transacao(id: Annotated[str, Field(min_length=1)], comentario: str) -> object:
    """Grava a descrição/comentário de uma transação (até 100 caracteres; texto vazio apaga).
    O `id` vem do campo `id` de buscar_transacoes. Aparece no extrato do app para o usuário.
    Para várias transações, chame uma vez para cada."""
    comentario = comentario.strip()
    if len(comentario) > 100:
        raise AppError("too_long", "Comentário passa de 100 caracteres; encurte.")
    return _changed(call("PATCH", "/transactions/comment", body={"id": id.strip(), "comment": comentario}),
                    "Nenhuma transação com esse id (ou o comentário já era esse).")


@tool
@app.answers
def mudar_categoria(ids: Ids, categoria: Annotated[str, Field(min_length=1)]) -> dict:
    """Muda (ou confirma) a categoria de uma ou mais transações (até 200).
    `categoria` é o NOME exato de uma categoria existente (ferramenta categorias); `ids` vêm de
    buscar_transacoes. Devolve transações parecidas que talvez mereçam a mesma categoria:
    ofereça ao usuário, não mude essas sem ele pedir."""
    ids = _clean(ids, 200)
    near = call("POST", "/categories/transactions/review", body={"transactions": [{"id": i, "category": categoria.strip()} for i in ids]})
    near = [t for t in (near if isinstance(near, list) else []) if t.get("id") not in ids]
    return {"ok": True, "alteradas": len(ids), "parecidas": near[:20]}


@tool
@app.answers
def ocultar_transacoes(ids: Ids, ocultar: bool = True) -> object:
    """Oculta (ocultar=true) ou volta a mostrar (ocultar=false) transações nos totais e no extrato
    do app — ex.: transferência entre contas do próprio usuário. Até 100 ids de buscar_transacoes."""
    return _changed(call("PATCH", "/transactions/hide" if ocultar else "/transactions/unhide", body={"ids": _clean(ids, 100)}),
                    "Nada mudou: ids não encontrados ou já estavam assim.")


class Budget(BaseModel):
    categoria: str = Field(description="nome exato, da ferramenta categorias")
    valor: float | str = Field(description="em reais; 0 tira o orçamento")


def _reais(v) -> float | None:
    if isinstance(v, str):
        v = v.replace("R$", "").replace(" ", "")
        if "," in v or re.fullmatch(r"\d{1,3}(\.\d{3})+", v):      # 8.750 / 8.750,50
            v = v.replace(".", "").replace(",", ".")
        try:
            v = float(v)
        except ValueError:
            return None
    return round(float(v), 2) if 0 <= v <= 10_000_000 else None


def _categories() -> list:
    st, d = request("GET", "/categories")
    if st != 200 or not isinstance(d, list):
        raise refused(st, d)
    return d


@tool
@app.answers
def definir_orcamentos(itens: Annotated[list[Budget], Field(min_length=1, max_length=80)]) -> dict:
    """Define o orçamento (teto mensal, em reais) de uma ou mais categorias — o mesmo que
    "Orçamento" no app do Grana Smart. `itens` = [{"categoria": "<nome exato da ferramenta
    categorias>", "valor": 8750}, ...]; valor 0 tira o orçamento da categoria.
    Só muda as categorias citadas; as outras ficam como estão. Se o usuário já disse a categoria e
    o valor, grave direto; pergunte só o que faltar. Depois mostre o antes → depois."""
    cats = _categories()
    by_id = {str(c["_id"]): c for c in cats if c.get("_id")}
    by_name = {plain(c.get("name")): c for c in cats if c.get("name")}
    body, changes, wrong = [], [], []
    for it in itens:
        c, v = by_id.get(it.categoria.strip()) or by_name.get(plain(it.categoria)), _reais(it.valor)
        if not c:
            wrong.append(f"categoria não encontrada: {it.categoria!r}")
        elif v is None:
            wrong.append(f"valor inválido para {c.get('name')}: {it.valor!r} (0 a 10 milhões)")
        else:
            body.append({"categoryId": str(c["_id"]), "budget": v})
            changes.append({"categoria": c.get("name"), "antes": c.get("budget") or 0, "depois": v})
    if wrong:
        raise AppError("invalid", "Nada foi gravado.", problemas=wrong, categorias=sorted(c["name"] for c in cats if c.get("name")))
    st, d = request("POST", "/categories/budgets", body={"budgets": body})
    if st >= 400:
        raise refused(st, d)
    try:      # what was really saved
        now = {str(c.get("_id")): c.get("budget") or 0 for c in _categories()}
        for m, b in zip(changes, body):
            m["confirmado"] = now.get(b["categoryId"]) == b["budget"]
    except AppError:
        pass
    return {"ok": True, "mudancas": changes}
