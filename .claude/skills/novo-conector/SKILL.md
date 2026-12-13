---
name: novo-conector
description: Implementa um conector de canal de saída do BPI (WhatsApp, Slack, Teams, webhook...) atrás da interface `Connector.send`. Use quando pedirem um canal novo de envio ou mudarem como uma mensagem do outbox é entregue.
---

# Novo conector de canal

Leia `src/bpi/channels/__init__.py` (interface) e `src/bpi/channels/smtp.py` (exemplo completo).

## Contrato

```python
@dataclass
class MeuConector:
    name: str = "meu_conector"

    @classmethod
    def from_env(cls) -> "MeuConector": ...        # configuração só por variável de ambiente

    def send(self, msg: OutboundMessage) -> str | None:  # devolve o id do provedor
        ...
```

Registre em `_register_builtin()` com `register_connector("meu_conector", MeuConector.from_env)`
e ative com `BPI_CHANNELS="email=smtp,whatsapp=meu_conector"`.

## Classificar erros (o ponto que mais dá problema)

| Situação | Levante | Efeito |
|---|---|---|
| Destinatário inválido ou recusado, conteúdo rejeitado | `PermanentError` | vai para `failed`, sem retry |
| Rede, timeout, 429, 5xx do provedor | qualquer outra exceção | retry com backoff até expirar |
| **Credencial errada / não autorizado** | exceção comum (temporária) | **não** use `PermanentError`: uma senha errada descartaria a fila inteira (veja `AUTH_CODES` no SMTP) |

## Regras

- O conector não decide **se** envia: isso já passou pela aprovação. Ele só entrega.
- Entrega é "pelo menos uma vez": use `msg.id` como chave de idempotência no provedor quando houver.
- Segredos (tokens, senhas) só no `.env`; documente as variáveis no `.env.example` sem valores.
- Valide o destinatário (formato, sem `\r\n`) antes de chamar a rede.

## Testes

Em `tests/test_dispatcher.py`: um fake do cliente do provedor (como `_FakeSMTP`) cobrindo sucesso,
erro permanente, erro temporário e erro de autenticação. Integração real só atrás de uma
variável `BPI_<CANAL>_TEST=1`, pulada por padrão.
