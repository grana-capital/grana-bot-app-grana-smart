"""Pix and transfers. NOTHING HERE PAYS: a transfer is only registered, and the money leaves when the owner opens the link and
authorizes it at the bank, with biometrics. The routes the bank calls after that are not used here, and must never be.

Before registering: one destination, a positive amount (only a copy-and-paste code may go without one), and the person's own ceiling,
if they set one in limites.json. Everything prepared goes to registro.jsonl, without key or link."""
import json
import os
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Annotated, Any

import grana_kit
from grana_kit import AppError
from pydantic import Field

from .core import NoAnswer, app, refused, request, tool

DIR = app.data / "pagamentos"
RETURN_URL = "https://granasmart.com.br/painel"      # where the bank sends the person back after the biometrics
RE_EMAIL = re.compile(r"^[\w.+-]+@[\w-]+\.[\w.-]+$")
RE_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_lock = threading.Lock()


def _bring_old(old: Path = Path(grana_kit.HOME) / "pagamentos") -> None:
    """Ceiling, day total and log from before this was an app. The ceiling is the person's: it must not vanish."""
    for n in ("limites.json", "dia.json", "registro.jsonl"):
        if (old / n).is_file() and not (DIR / n).exists():
            DIR.mkdir(parents=True, exist_ok=True)
            shutil.copy2(old / n, DIR / (n + ".tmp"))
            os.replace(DIR / (n + ".tmp"), DIR / n)


_bring_old()


def _read(name: str) -> dict:
    try:
        d = json.loads((DIR / name).read_text("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise AppError("unreadable", "Não consegui ler o teto de pagamentos desta conta. Nada foi registrado.") from None
    return d if isinstance(d, dict) else {}


def ceilings() -> dict:
    d = _read("limites.json")
    return {k: float(d[k]) if isinstance(d.get(k), (int, float)) else None for k in ("por_transacao", "por_dia")}


def day_total() -> float:
    d = _read("dia.json")
    return float(d.get("total", 0)) if d.get("dia") == time.strftime("%Y-%m-%d", time.gmtime()) else 0.0


def _add_to_day(amount: float) -> None:
    total = round(day_total() + amount, 2)
    DIR.mkdir(parents=True, exist_ok=True)
    grana_kit.write_private(DIR / "dia.json", json.dumps({"dia": time.strftime("%Y-%m-%d", time.gmtime()), "total": total}).encode())


def _log(**what) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    with open(DIR / "registro.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": round(time.time(), 3), **what}, ensure_ascii=False) + "\n")


AWAKE, WATCH = 30 * 60, 24 * 3600      # the machine stays up for the first; until the second, it looks whenever it is up


def _ended(t: dict, job: dict) -> str:
    """The sentence for the person, when the bank finished or refused."""
    amount = t.get("amount") if t.get("amount") is not None else job.get("amount")
    who = (t.get("receiverName") or job.get("receiver") or "").strip()
    what = (f" de {_brl(amount)}" if amount is not None else "") + (f" para {who.title() if who.isupper() else who}" if who else "")
    if t["status"] == "COMPLETED":
        return f"✅ Pix confirmado: o banco concluiu o pagamento{what}."
    return f"❌ O Pix{what} não foi concluído pelo banco, então nada saiu da sua conta. Se quiser, me peça que eu preparo um link novo."


def _brl(v) -> str:
    return "R$ " + f"{float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _look(job: dict, say) -> float | None:
    """Only reads. Nothing here registers, repeats or authorizes a Pix."""
    for t in _read_ok("/payments/transfers/history", {"limit": 50}).get("recentTransfers") or []:
        if t.get("transferId") == job["id"] and t.get("status") in ("COMPLETED", "FAILED"):
            say(_ended(t, job))
            return None
    return 20 if time.time() - job["started"] < AWAKE else 60


def _tell(text: str, *, cid: str = "", notify: bool = True) -> dict:
    """In the chat that prepared it. Prepared outside the app's chat, it also goes out on the channel the person chose."""
    return app.say(text, cid=cid, notify=not cid)


WATCHING = app.follow("pix.json", _look, limit=WATCH, awake=AWAKE, say=_tell)


def _watch(tid, amount, receiver: str) -> bool:
    """Follows the Pix, to tell the person when the bank finishes or refuses."""
    try:
        return bool(tid) and (WATCHING.start(str(tid), id=str(tid), amount=amount, receiver=receiver) or True)
    except (OSError, ValueError) as e:
        app.log(event="pix_not_watched", reason=type(e).__name__)
        return False


def classificar_chave(chave: str) -> dict:
    """Tipo provável da chave Pix e se o formato fecha. Não consulta o DICT."""
    c = (chave or "").strip().replace(" ", "")
    digitos = re.sub(r"\D", "", c)
    erros, tipo = [], "invalid"
    if not c:
        erros.append("chave vazia")
    elif RE_EMAIL.match(c):
        tipo = "email"
    elif RE_UUID.match(c):
        tipo = "random"
    elif c.startswith("+") and 12 <= len(digitos) <= 15:
        tipo = "phone"
    elif len(c) == 32 and re.match(r"^[0-9a-fA-F]{32}$", c):
        tipo = "random"  # chave aleatória (EVP) tem 32 caracteres hexadecimais
    elif len(digitos) == 11 and re.match(r"^[\d.\-]+$", c):
        tipo = "cpf" if digitos[2] != "9" or digitos[:2] == "55" else "phone"
        if digitos[:2] == "55" and len(digitos) == 13:
            tipo = "phone"
    elif len(digitos) == 14:
        tipo = "cnpj"
    elif len(digitos) in (10, 11):
        tipo = "phone"
    else:
        erros.append("não parece CPF, CNPJ, telefone, e-mail nem chave aleatória")
    if tipo in ("cpf", "cnpj"):
        if len(digitos) == 11 and not _cpf_ok(digitos):
            erros.append("CPF com dígito verificador inválido")
            tipo = "invalid"
        if len(digitos) == 14 and not _cnpj_ok(digitos):
            erros.append("CNPJ com dígito verificador inválido")
            tipo = "invalid"
    return {"chave": c, "tipo_provavel": tipo, "ok": not erros, "erros": erros}


def _cpf_ok(d: str) -> bool:
    if len(d) != 11 or d == d[0] * 11:
        return False
    for i in (9, 10):
        soma = sum(int(d[n]) * ((i + 1) - n) for n in range(i))
        dig = (soma * 10) % 11 % 10
        if dig != int(d[i]):
            return False
    return True


def _cnpj_ok(d: str) -> bool:
    if len(d) != 14 or d == d[0] * 14:
        return False
    pesos = ([5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2], [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
    for i, p in enumerate(pesos):
        soma = sum(int(d[n]) * p[n] for n in range(len(p)))
        dig = 11 - soma % 11
        if dig >= 10:
            dig = 0
        if dig != int(d[12 + i]):
            return False
    return True


def _read_ok(path: str, params: dict | None = None, *, body=None, method: str = "GET"):
    st, d = request(method, path, params, body, timeout=45)
    if st >= 400:
        raise refused(st, d)
    return d


Amount = Annotated[float | None, Field(description="em reais, ex.: 123.45")]
Few = Annotated[int, Field(ge=1, le=50)]


@tool
@app.answers
def contas_para_pagamento() -> dict:
    """De qual conta o dinheiro sai e para onde pode ir. Traz o `id` de cada conta — use
    esse id como `origem` (e como `conta_destino`, entre contas do mesmo dono)."""
    d = _read_ok("/dashboard")
    return {"contas": [{"id": c.get("id"), "banco": c.get("name"), "tipo": c.get("kind"), "numero": c.get("description"), "saldo": c.get("balance")}
                       for c in (d.get("bankAccounts") or {}).get("items") or []],
            "contas_manuais": [{"id": c.get("id"), "nome": c.get("name"), "tipo": "MANUAL", "saldo": c.get("balance")}
                               for c in (d.get("manualAccounts") or {}).get("items") or []]}


@tool
@app.answers
def validar_chave_pix(chave: str) -> dict:
    """Confere o formato de uma chave Pix (CPF, CNPJ, telefone, e-mail ou aleatória) antes
    de usar. Não pergunta ao banco de quem é a chave: quem recebe aparece na página do banco."""
    return classificar_chave(chave)


@tool
@app.answers
def bancos_para_transferencia(filtro: str | None = None, limite: Annotated[int, Field(ge=1, le=60)] = 25) -> dict:
    """Instituições (com o ISPB) para transferir por agência e conta, quando o recebedor não
    tem chave Pix. `filtro` casa com nome, razão social ou código."""
    d = _read_ok("/payments/banks")
    if f := (filtro or "").strip().lower():
        d = [b for b in d if f in (b.get("name") or "").lower() or f in (b.get("fullName") or "").lower() or f == str(b.get("code") or "")]
    return {"total": len(d), "bancos": d[:limite]}


def _destination(chave_pix, conta_destino, dados_bancarios, copia_e_cola) -> tuple[str, dict]:
    if sum(1 for x in (chave_pix, conta_destino, dados_bancarios, copia_e_cola) if x) != 1:
        raise AppError("destination", "Informe exatamente um destino: chave_pix, conta_destino, dados_bancarios ou copia_e_cola.")
    if chave_pix:
        k = classificar_chave(chave_pix)
        if not k["ok"]:
            raise AppError("pix_key", "Chave Pix inválida: " + "; ".join(k["erros"]) + ".")
        return "pix_chave", {"destinationPixKey": k["chave"]}
    if conta_destino:
        return "conta_propria", {"destination": conta_destino}
    if dados_bancarios:
        if missing := [k for k in ("name", "taxId", "ispb", "branchCode", "number") if not dados_bancarios.get(k)]:
            raise AppError("missing", f"Faltam dados do recebedor: {', '.join(missing)}.")
        return "dados_bancarios", {"destinationBankAccount": dados_bancarios}
    return "copia_e_cola", {"destinationQrCode": copia_e_cola.strip()}


def _within(amount: float) -> None:
    top, done = ceilings(), day_total()
    if top["por_transacao"] is not None and amount > top["por_transacao"]:
        raise AppError("ceiling", f"Valor acima do teto por transação (R$ {top['por_transacao']:.2f}), definido pelo próprio usuário.")
    if top["por_dia"] is not None and done + amount > top["por_dia"]:
        raise AppError("ceiling", f"Isso passaria do teto do dia (R$ {top['por_dia']:.2f}; já preparado hoje: R$ {done:.2f}).")


def _register(body: dict) -> tuple[int, object]:
    try:
        return request("POST", "/payments/transfers", body=body, timeout=45)
    except NoAnswer:      # never again by itself: it may have been registered
        raise NoAnswer("O Grana Smart não respondeu, e não sei se a transferência foi registrada. Nada saiu da conta. Confira em "
                       "historico_de_pix antes de preparar outra.") from None


@tool
@app.answers
def preparar_transferencia(origem: Annotated[str, Field(description="id da conta que paga, de contas_para_pagamento", min_length=1)],
                           valor: Amount = None, chave_pix: str | None = None, conta_destino: str | None = None,
                           dados_bancarios: dict[str, Any] | None = None, copia_e_cola: str | None = None,
                           biometria: bool | None = None) -> dict:
    """REGISTRA uma transferência/Pix e devolve o LINK de autorização. Nada sai da conta aqui:
    quem paga é o dono, abrindo o link e autorizando no banco com biometria.
    
    `biometria`: com chave Pix ou copia e cola, o padrão (None) tenta o Pix por biometria —
    o dono toca no link e confirma com a biometria na hora, sem abrir o app do banco (na
    primeira vez com aquele banco, ele cria o vínculo antes). Se a conta não tiver esse
    recurso, volta sozinho para o link comum. `biometria=false` força o link comum.
    
    Um destino por chamada: `chave_pix` (terceiro por chave), `conta_destino` (outra conta do
    mesmo dono), `dados_bancarios` {nome, taxId, ispb, branchCode, number, accountType} ou
    `copia_e_cola` (o texto do QR completo). `valor` em reais é obrigatório, menos no copia e
    cola — e um código com valor paga o valor dele.
    
    Antes de chamar, mostre ao usuário: de qual conta sai, quem recebe, quanto, e peça a
    confirmação. Depois de chamar, mande o link e diga que só o banco autoriza. NUNCA diga
    que a transferência foi feita ou está a caminho: ela nasce apenas registrada."""
    kind, where = _destination(chave_pix, conta_destino, dados_bancarios, copia_e_cola)
    if valor is None and kind != "copia_e_cola":
        raise AppError("amount", "Informe o valor em reais (ex.: 123.45).")
    if valor is not None:
        valor = round(valor, 2)
        if not 0 < valor < float("inf"):
            raise AppError("amount", "O valor deve ser maior que zero.")
    by_bio = biometria is not False and kind in ("pix_chave", "copia_e_cola")
    if biometria and not by_bio:
        raise AppError("biometrics", "O Pix por biometria aceita só chave Pix ou copia e cola; use biometria=false para este destino.")
    body, no_bio = {"origin": origem, **where, **({} if valor is None else {"amount": valor})}, ""
    with _lock:      # two at once must not both fit under the day's ceiling
        if valor is not None:
            _within(valor)
        st, d = _register({**body, "jsr": True, "returnUrl": RETURN_URL} if by_bio else body)
        if by_bio and st == 422 and isinstance(d, dict) and d.get("error") == "JSR_UNAVAILABLE":      # refused: nothing was registered
            by_bio, no_bio = False, "o Pix por biometria ainda não está liberado para esta conta"
            st, d = _register(body)
        if st >= 400 or not isinstance(d, dict) or not d.get("url"):
            _log(evento="falha", tipo=kind, status=st)
            raise AppError("refused", "Não consegui registrar a transferência.", status=st, detail=(d.get("message") if isinstance(d, dict) else d) or "")
        if amount := d.get("amount") or valor:
            _add_to_day(float(amount))
    _log(evento="preparada", tipo=kind, valor=d.get("amount"), status=st, biometria=by_bio)
    receiver = (d.get("destinationBankAccount") or {}).get("name") or ""
    watched = _watch(d.get("id"), d.get("amount"), receiver)
    return {
        "registrada": True, "pago": False, "modo": "pix_por_biometria" if by_bio else "link_do_banco",
        "id_publico": d.get("publicId"), "id_transferencia": d.get("id"), "link_de_autorizacao": d["url"],
        "valor": d.get("amount"), "conta_origem": d.get("origin"),
        "destino": d.get("destinationPixKey") or d.get("destination") or receiver or "copia e cola", "codigo_diz": d.get("destinationQrCodeDetails"),
        "aviso": ("Nada saiu da conta. O usuário toca no link e confirma com a biometria, sem abrir o app do banco (se for a primeira vez com "
                  "esse banco, ele cria o vínculo antes; nas próximas é só confirmar). O link vale poucos dias. " if by_bio else
                  "Nada saiu da conta. O usuário precisa abrir o link e autorizar no banco com biometria. ") + "Nunca diga que o pagamento foi feito.",
        "acompanhamento": ("Vou avisar sozinho quando o banco concluir ou recusar (pode dizer isso ao usuário). Se ele demorar mais de 30 minutos para autorizar, o aviso pode atrasar." if watched else
                           "Sem acompanhamento automático: se ele perguntar, use status_do_pagamento."),
        **({"valor_obs": "o valor do código só aparece na hora de confirmar o pagamento"} if by_bio and d.get("amount") is None else {}),
        **({"biometria_indisponivel": no_bio} if no_bio else {})}


@tool
@app.answers
def bancos_com_biometria() -> dict:
    """Bancos em que o usuário já tem vínculo para Pix por biometria (confirma na hora, sem
    abrir o app do banco). Um vínculo criado fora do Grana Smart pode não aparecer."""
    st, d = request("GET", "/payments/jsr-links")
    if st == 422 and isinstance(d, dict) and d.get("error") == "JSR_UNAVAILABLE":
        return {"disponivel": False, "motivo": "o Pix por biometria ainda não está liberado para esta conta"}
    if st != 200 or not isinstance(d, list):
        raise refused(st, d)
    return {"disponivel": True, "bancos": [{"banco": b.get("bank"), "id_participante": b.get("participantId")} for b in d]}


@tool
@app.answers
def historico_de_pix(de: str | None = None, ate: str | None = None, limite: Few = 15) -> object:
    """Quem o usuário já pagou por dentro do Grana Smart (favorecidos + transferências
    recentes), com valores e status. Só cobre o que passou por aqui."""
    return _read_ok("/payments/transfers/history", {"startDate": de, "endDate": ate, "limit": limite})


@tool
@app.answers
def historico_com_favorecido(destino_id: str, de: str | None = None, ate: str | None = None, limite: Few = 15) -> object:
    """Histórico das transferências feitas a um favorecido. `destino_id` é o `recipientId`
    que vem de historico_de_pix."""
    return _read_ok("/payments/transfers/history/query", method="POST",
                    body={"recipientId": destino_id, "startDate": de, "endDate": ate, "limit": limite})


@tool
@app.answers
def status_do_pagamento(id_transferencia: str) -> dict:
    """Situação de um pagamento preparado: passe o `id_transferencia` devolvido por
    preparar_transferencia (ou o `transferId` de historico_de_pix). Responde `situacao`:
    `pago` (o banco concluiu; pode confirmar ao usuário), `nao_pago` (falhou/recusado, com o
    motivo) ou `aguardando` (o usuário ainda não autorizou ou o banco está processando)."""
    # /payments/<id>/status wants the provider's id and answers 404 to ours; the history has the status by transferId
    d = _read_ok("/payments/transfers/history", {"limit": 50})
    for t in d.get("recentTransfers") or []:
        if t.get("transferId") == id_transferencia.strip():
            return {"situacao": {"COMPLETED": "pago", "FAILED": "nao_pago"}.get(t.get("status"), "aguardando"), "status": t.get("status"),
                    "motivo": t.get("reason"), "valor": t.get("amount"), "recebedor": t.get("receiverName"),
                    "conta_origem": t.get("originBank"), "criada_em": t.get("date")}
    raise AppError("not_found", "Transferência não encontrada nas 50 mais recentes. Use o id_transferencia de preparar_transferencia.")


@tool
@app.answers
def reenviar_comprovante(id_transferencia: Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]+$")]) -> object:
    """Pede o reenvio do comprovante de uma transferência já autorizada (o id interno, o
    `id_transferencia` de preparar_transferencia ou o `transferId` de historico_de_pix)."""
    return _read_ok(f"/payments/transfers/{id_transferencia}/receipt", method="POST")
