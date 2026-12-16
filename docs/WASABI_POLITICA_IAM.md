# Wasabi — permitir apagar PDFs pelo RedGED

O RedGED usa a **access key** em `backend/.env` (`REDGED_WASABI_ACCESS_KEY_ID`).  
Ser **admin** no app nao altera essa politica: o Wasabi exige `s3:DeleteObject` na IAM do **sub-usuario** dessa chave.

## Sintoma

`Access Denied` ao **Remover guia enviada** ou **Apagar** em Integracao → Objetos no bucket.

## Passos (Wasabi Console)

1. Acesse [Wasabi Console](https://console.wasabisys.com/) → **Access Keys**.
2. Abra o **sub-usuario** ligado a `REDGED_WASABI_ACCESS_KEY_ID` do `.env`.
3. **Policies** → crie ou edite uma politica e cole o JSON gerado pelo RedGED:
   - **Integracao** → **Ver politica IAM recomendada**, ou
   - no servidor: `python manage.py redged_wasabi_iam_policy`
4. Salve e aguarde ~1–2 minutos.
5. **Integracao** → **Testar Wasabi** — deve indicar `DeleteObject OK`.

## Politica minima (exemplo)

Substitua `SEU-BUCKET` e o prefixo `redged` se o seu `.env` for diferente:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "RedGEDListBucket",
      "Effect": "Allow",
      "Action": ["s3:ListBucket"],
      "Resource": ["arn:aws:s3:::SEU-BUCKET"],
      "Condition": {
        "StringLike": {
          "s3:prefix": ["redged/*"]
        }
      }
    },
    {
      "Sid": "RedGEDObjectAccess",
      "Effect": "Allow",
      "Action": [
        "s3:GetObject",
        "s3:PutObject",
        "s3:DeleteObject",
        "s3:HeadObject"
      ],
      "Resource": ["arn:aws:s3:::SEU-BUCKET/redged/*"]
    }
  ]
}
```

## Conferencia

- Upload (Enviar lote): `PutObject`
- Listar objetos no app: `ListBucket` + prefixo
- Apagar: `DeleteObject`
