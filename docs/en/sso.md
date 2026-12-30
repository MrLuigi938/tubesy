# Signing in with Authentik, Authelia, Keycloak and others

[← Back to the README](../../README.md) · [Deutsch](../de/sso.md)

Tubesy speaks **OpenID Connect**: users sign in with their central account, and the service takes care of two-factor codes and passkeys.

## Setup

1. In Tubesy open **Admin → Sign-in services → Add service** and pick the service.
2. Copy the **redirect address** shown there, for example `https://tubesy.example.com/api/auth/oidc/authentik/callback`. If it says `http://` instead of `https://` or has the wrong name, enter the *Public address of Tubesy* at the bottom of the page.
3. Create an application with this address at the service.
4. Enter **issuer URL**, **client ID** and **client secret** in Tubesy and save. Tubesy checks right away whether the service answers.

### Authentik

*Applications → Applications → Create with Provider*, type **OAuth2/OpenID**, client type *Confidential*, the redirect address as *Strict*. Issuer URL: `https://auth.example.com/application/o/<slug>/`. Groups come with the scope `profile`.

### Authelia

```yaml
identity_providers:
  oidc:
    clients:
      - client_id: tubesy
        client_name: Tubesy
        client_secret: '<hash of the secret>'
        redirect_uris: ['https://tubesy.example.com/api/auth/oidc/authelia/callback']
        scopes: [openid, profile, email, groups]
```

Issuer URL: `https://auth.example.com`.

### Others

| Service | Issuer URL |
|---|---|
| Keycloak | `https://auth.example.com/realms/<realm>` (for groups add a *Group Membership* mapper with the claim `groups`) |
| Pocket ID | `https://id.example.com` |
| Google | `https://accounts.google.com` (knows no groups) |
| Microsoft Entra ID | `https://login.microsoftonline.com/<tenant>/v2.0` |

Any other service with OpenID Connect works through *Other*.

## Who gets in?

- **Create new users automatically:** whoever signs in for the first time gets an account with the default quota. Off: only linked accounts get in.
- **Only these groups:** everybody else is turned away. Left empty, everyone the service signs in may enter. With Google that means **anybody with a Google account**, as long as new users are created automatically.
- **Group of the administrators:** checked at every sign-in. Empty: you assign roles in Tubesy. The last administrator never loses the role.

## Linking existing accounts

Sign in with your password, then **Account → Sign-in services → Link**. Tubesy never links accounts by user name or e-mail address on its own: both can often be chosen freely, which would let somebody take over a foreign account.

## Switching off passwords

Turn off **Admin → Sign-in services → Allow signing in with a password**. Administrators can still use theirs in case the service is down.

## Good to know

- If you block somebody only at the service, existing Tubesy sessions go on until they expire. Block the user in Tubesy as well; that takes effect at once.
- If Authentik or Authelia also guards Tubesy *from the front*, the exception for the app files is still needed: [reverse proxy](reverse-proxy.md).
