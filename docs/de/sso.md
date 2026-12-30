# Anmeldung über Authentik, Authelia, Keycloak & Co.

[← Zurück zur README](../../README.de.md) · [English](../en/sso.md)

Tubesy spricht **OpenID Connect**. Damit melden sich Benutzer mit ihrem zentralen Konto an; Zwei-Faktor-Codes und Passkeys übernimmt der Dienst.

## Einrichten

1. In Tubesy **Verwaltung → Anmeldedienste → Dienst hinzufügen** öffnen und den Dienst wählen.
2. Die angezeigte **Weiterleitungs-Adresse** kopieren, zum Beispiel `https://tubesy.example.com/api/auth/oidc/authentik/callback`. Steht dort `http://` statt `https://` oder ein falscher Name, unten auf der Seite die *Öffentliche Adresse von Tubesy* eintragen.
3. Beim Dienst eine Anwendung mit dieser Adresse anlegen.
4. **Issuer-URL**, **Client-ID** und **Client-Secret** in Tubesy eintragen und speichern. Tubesy prüft sofort, ob der Dienst antwortet.

### Authentik

*Applications → Applications → Create with Provider*, Typ **OAuth2/OpenID**, Client-Typ *Confidential*, die Weiterleitungs-Adresse als *Strict*. Issuer-URL: `https://auth.example.com/application/o/<slug>/`. Die Gruppen kommen mit dem Scope `profile`.

### Authelia

```yaml
identity_providers:
  oidc:
    clients:
      - client_id: tubesy
        client_name: Tubesy
        client_secret: '<Hash des Secrets>'
        redirect_uris: ['https://tubesy.example.com/api/auth/oidc/authelia/callback']
        scopes: [openid, profile, email, groups]
```

Issuer-URL: `https://auth.example.com`.

### Andere

| Dienst | Issuer-URL |
|---|---|
| Keycloak | `https://auth.example.com/realms/<realm>` (für Gruppen einen *Group Membership*-Mapper mit dem Claim `groups` anlegen) |
| Pocket ID | `https://id.example.com` |
| Google | `https://accounts.google.com` (kennt keine Gruppen) |
| Microsoft Entra ID | `https://login.microsoftonline.com/<tenant>/v2.0` |

Jeder andere Dienst mit OpenID Connect geht über *Anderer*.

## Wer darf hinein?

- **Neue Benutzer automatisch anlegen:** Wer sich zum ersten Mal anmeldet, bekommt ein Konto mit dem Standard-Kontingent. Ist das aus, kommen nur verknüpfte Konten herein.
- **Nur diese Gruppen:** Alle anderen werden abgewiesen. Ohne Angabe darf jeder, den der Dienst anmeldet. Bei Google heißt das: **jeder mit einem Google-Konto**, solange neue Benutzer automatisch angelegt werden.
- **Gruppe der Administratoren:** Wird bei jeder Anmeldung abgeglichen. Leer: Rollen vergibst du in Tubesy. Der letzte Administrator verliert die Rolle nie.

## Vorhandene Konten verknüpfen

Mit Passwort anmelden, dann **Konto → Anmeldedienste → Verknüpfen**. Tubesy verbindet Konten nie von selbst über Benutzername oder E-Mail-Adresse: Beide sind oft frei wählbar, und so könnte jemand ein fremdes Konto übernehmen.

## Passwort abschalten

**Verwaltung → Anmeldedienste → Anmeldung mit Passwort erlauben** ausschalten. Administratoren kommen weiterhin mit Passwort herein, falls der Dienst ausfällt.

## Gut zu wissen

- Sperrst du jemanden nur beim Dienst, laufen bestehende Tubesy-Sitzungen bis zum Ablauf weiter. Sperre den Benutzer auch in Tubesy, das wirkt sofort.
- Steht Authentik oder Authelia zusätzlich als Schutz *vor* Tubesy, bleibt die Ausnahme für die App-Dateien nötig: [Reverse Proxy](reverse-proxy.md).
