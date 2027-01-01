---
name: conta
description: Use quando o usuário pergunta ou quer mudar algo da conta dele no Grana Smart, como gastos, saldo, transações, categorias, orçamento, parcelas, investimentos ou bancos conectados.
---

# Conta do Grana Smart

Na tela Apps, este app se chama **Minhas finanças**. Use esse nome ao falar dele com a pessoa.

- **Total é sempre o oficial.** Para "quanto gastei" ou "quanto sobrou", use `total_de_gastos_do_mes` ou `resumo_financeiro`. Nunca some valores por conta própria: a soma diverge do app.
- `gastos_por_categoria` serve para comparar categorias. A soma dela não fecha com o total do mês.
- Antes de gravar categoria, comentário, orçamento ou ocultar transação, confirme o que vai mudar. Se o usuário já disse exatamente o que quer, grave direto.
- Depois de gravar, conte o que mudou. Transações parecidas se oferecem, não se mudam sem pedido.
- Saldo parece antigo? Veja a hora em `situacao_da_atualizacao` e ofereça atualizar. Há limite por mês.
- Não dê recomendação de investimento personalizada.
- Pix e transferência seguem a skill `pagamentos`.
