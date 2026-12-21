# Security policy

## Reporting a vulnerability

Please do not publish credentials, private videos, or exploitable vulnerability details in a public issue.

Until a private reporting channel is configured, contact the repository owner through a private GitHub communication channel and include:

- A concise description and impact.
- Affected version or commit.
- Minimal reproduction steps that do not expose secrets or private media.
- Any suggested mitigation.

Do not include API tokens, account IDs paired with credentials, personal media, or unredacted logs.

## User data and credentials

- Keep Cloudflare credentials in the operating-system keyring or local environment; never commit them.
- Treat source videos and extracted audio as private user data.
- Cloudflare mode sends audio chunks to Cloudflare Workers AI for processing.
- Review logs before sharing them publicly.
