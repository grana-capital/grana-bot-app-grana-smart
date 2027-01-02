"""Grana Smart app: the bot's tools for the person's account, and the account pages. No tool moves money."""
from . import banks, icon_ai, money, pages, pix  # noqa: F401  (each one declares its tools, or what the pages call)
from .core import app, plugin  # noqa: F401


@app.service("grana.leave_warning")
def leave_warning():
    return {"text": "Sem este app, o Grana Smart deixa de consultar seus gastos, saldos e investimentos na conversa e de preparar Pix. "
                    "Lembretes que usam a conta param de trazer os números. Sua conta e seus bancos continuam como estão."}
