# Google agents — setup & login

Connect [Google Calendar](catalogue-google-calendar.html), [Gmail](catalogue-gmail.html),
or both to Wactorz. Set up an OAuth client in Google Cloud, sign in once on the computer
running Wactorz, then try a read-only request in the dashboard. One OAuth client can serve
both agents.

## 1. Create a Cloud project & enable APIs

Select or create a Google Cloud project. In the [API Library](https://console.cloud.google.com/apis/library),
enable the APIs for the agents you plan to use.

| Agent | Required API | Optional hosted MCP service |
|---|---|---|
| Google Calendar | Google Calendar API (`calendar-json.googleapis.com`) | Calendar MCP API (`calendarmcp.googleapis.com`) |
| Gmail | Gmail API (`gmail.googleapis.com`) | Gmail MCP API (`gmailmcp.googleapis.com`) |

For hosted MCP, install `wactorz[mcp]` and enable the matching service. Wactorz tries
hosted MCP first and can use Google's REST API for supported operations if hosted MCP
is unavailable or denies access. The REST path also works without the `mcp` extra.

## 2. Configure the OAuth consent screen

1. In **Google Auth Platform → Branding**, set the app name and support and contact emails.
2. For a personal Gmail account, choose **External** under **Audience**. Leave the app in
   **Testing** and add the Google account you will sign in with under **Test users**. If
   your Workspace organization permits an **Internal** app, use an account in that organization.
3. In **Data Access → Add or Remove Scopes**, add the scopes for the services you enabled.

| Agent | Scopes, each with the prefix `https://www.googleapis.com/auth/` |
|---|---|
| Google Calendar | `calendar.calendarlist.readonly`, `calendar.events`, `calendar.events.freebusy`, `calendar.events.readonly` |
| Gmail | `gmail.readonly`, `gmail.compose`, `gmail.labels` |

The sign-in command requests these scopes by default. Gmail's `gmail.readonly` and
`gmail.compose` are restricted scopes. [Google Calendar MCP setup](https://developers.google.com/workspace/calendar/api/guides/configure-mcp-server) ·
[Google Gmail MCP setup](https://developers.google.com/workspace/gmail/api/guides/configure-mcp-server)

## 3. Create the OAuth client

Go to **Google Auth Platform → Clients → Create client**, choose **Web application**, and
enter a name such as `Wactorz`. Add this exact **Authorized redirect URI** for either agent.

```text
http://localhost:8765/oauth/callback
```

For hosted Calendar or Gmail MCP, select **Use this client for an AI-powered agent**.
When you create the client, save both the **Client ID** and the full **Client secret**.
Google shows the full secret when you create it. If you later see only its last four
characters, use **Add Secret** on the same client and save the new value.
[Google OAuth client help](https://support.google.com/cloud/answer/15549257?hl=en)

## 4. Configure `.env`

Open the `.env` used by the Wactorz instance you want to connect. If you run from a clone,
edit `.env` in that checkout. Fill in the credentials for each agent you plan to use.

```bash
# Calendar
CALENDAR_MCP_CLIENT_ID=<OAuth client ID>
CALENDAR_MCP_CLIENT_SECRET=<full OAuth client secret>

# Gmail (reuse the same client, or a separate one)
GMAIL_MCP_CLIENT_ID=<OAuth client ID>
GMAIL_MCP_CLIENT_SECRET=<full OAuth client secret>
```

The client ID usually ends in `.apps.googleusercontent.com`. Paste the full secret from
that client into the separate `CLIENT_SECRET` setting. Keep `.env`, the secret, and the
token files private. [Configuration](configuration.md#catalogue-agents) lists the optional
redirect, scope, and token-file settings.

## 5. Log in once

From the same checkout or installation environment you use to run Wactorz, run the
sign-in command for the service you configured.

```bash
wactorz-google-login calendar
wactorz-google-login gmail
```

On Windows, if you use a local `.venv` without activating it, call its launcher directly.
Use `gmail` in place of `calendar` to sign in to Gmail.

```powershell
.\.venv\Scripts\wactorz-google-login.exe calendar
```

Approve access in the browser with the account you configured under **Audience**.
Look for `Calendar: authorized` or `Gmail: authorized` in the terminal. The token is saved
under `~/.wactorz/` by default, where the running agent can reuse and refresh it. If you edited
`.env` while Wactorz was running, restart Wactorz so it loads the new credentials.

## 6. Verify in the dashboard

Send the matching request in Wactorz chat. Compare the reply with the same account in
Google Calendar or Gmail. An empty result is expected if the account has no upcoming events
or unread email.

```text
@google-calendar-agent list events
@gmail-agent any unread email?
```

If you see `REST fallback will be used` after authorization, try the same read-only request
to verify access through Google's REST API. For a separate hosted Calendar MCP check, use
`calendar_mcp_list_tools` and run a read-only tool from that list with `calendar_mcp_call_tool`.
Listing tools verifies discovery. A successful tool call verifies execution.
[Wactorz MCP tools](interfaces.md#mcp-server-requires-extra)

## Troubleshooting

- **`invalid_client`** means Google rejected the OAuth credentials. Check that the ID and
  full secret come from the same **Web application** client. If the ID is in both fields or
  the secret is masked, replace the secret and rerun sign-in.
- **`redirect_uri_mismatch`** means the callback differs from the authorized redirect URI.
  Check the scheme, hostname, port, and path against the exact URI in step 3.
- **"Access blocked"** can occur when an External app is in Testing and the account is
  missing from **Test users**. Add the account under **Audience** and sign in again.
- **"Not authenticated for Google Calendar" or "Not authenticated for Google Gmail"** means
  the agent has no access token. Run sign-in for that service from the same environment as
  the running Wactorz instance. If you set a custom `*_MCP_TOKEN_FILE`, use the same path for
  sign-in and for the agent.
- **"The caller does not have permission"** from hosted MCP can indicate a Google access
  restriction. Check that the MCP API is enabled and the OAuth client is marked for AI agent
  use. A successful fallback read also confirms the saved token works.
- **Port `8765` is already in use**. Close the other sign-in session and retry.

## Security notes

- Tokens live in `~/.wactorz/*_token.json` (user-only permissions). Secrets come only from
  environment variables and are never sent to the dashboard or logged.
- Calendar events and email content can contain untrusted text — treat them as data and
  review any create/delete/draft actions.
