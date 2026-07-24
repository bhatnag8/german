# German Audio

FastAPI service for globally deduplicated German pronunciation audio. It is
designed to run identically on both Oracle nodes behind the existing load
balancer.

## Request flow

`GET /v1/audio?text=Schmetterling`:

1. Normalize the text to Unicode NFC and collapse whitespace.
2. Hash the normalized text together with the full Polly configuration and
   cache version.
3. Return the node's local atomic filesystem cache when present.
4. Return and locally cache the shared S3 object when present.
5. Acquire an S3 conditional-write lock on a true miss.
6. Recheck S3, synthesize with Polly once, upload to S3, then cache locally.

The S3 lock deduplicates simultaneous requests across both nodes. A bounded
poll handles another node's active generation; stale locks are recovered with
conditional deletion. No SQL database or Redis is required.

## Local development

Requires Python 3.11 or newer.

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
pytest
uvicorn app.main:app --reload --port 3020
```

Without `AWS_REGION` and `S3_BUCKET`, the process starts safely:
`/healthz` returns 200, `/readyz` and audio generation return 503.

## API

- `GET /healthz` — process health
- `GET /readyz` — 200 only when S3 and Polly are configured
- `GET /v1/audio?text=...` — MP3 audio by default

Audio responses include:

- `ETag`: deterministic audio identity
- `Cache-Control: public, max-age=86400, stale-while-revalidate=604800`
- `X-German-Audio-Key`: SHA-256 identity
- `X-German-Audio-Version`: cache/voice configuration version
- `X-German-Cache`: `local`, `s3`, `s3-wait`, `s3-race`, or `generated`

Conditional requests using `If-None-Match` receive `304 Not Modified`.

Input is limited to 160 Unicode characters by default. It permits Latin-script
German words and phrases plus normal sentence punctuation, while rejecting
digits, URLs, emoji, control characters, and non-Latin scripts.

## Authentication and throttling

Set `API_TOKEN` to require either:

```text
X-API-Token: <token>
```

or `Authorization: Bearer <token>`. Leave it blank for a public endpoint.
An in-process sliding-window limiter is enabled per node. Set
`TRUST_X_FORWARDED_FOR=true` only when clients cannot bypass the trusted load
balancer/proxy; otherwise spoofed headers could evade rate limits.

For a public mobile app, a static token is only a speed bump, not a secret.
Infrastructure-level throttling and strict input validation remain important.

## AWS permissions

Give the dedicated runtime IAM user only this access, replacing the bucket:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["polly:DescribeVoices", "polly:SynthesizeSpeech"],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::YOUR_BUCKET"
    },
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
      "Resource": [
        "arn:aws:s3:::YOUR_BUCKET/audio/*",
        "arn:aws:s3:::YOUR_BUCKET/locks/*"
      ]
    }
  ]
}
```

The runtime credentials belong in `/etc/german-audio/runtime.env`, readable
only by the service account. Never commit them or include them in the iOS app.
Rotate long-lived credentials and prefer a secret manager when practical.

## Deployment layout

```text
/opt/german-audio/current/       application checkout/release
/opt/german-audio/venv/          Python virtual environment
/etc/german-audio/runtime.env    root-owned environment and credentials
/var/lib/german-audio/cache/     expendable node-local hot cache
```

Templates live in `deploy/`. The systemd unit binds only to
`127.0.0.1:3020`; Caddy is the public reverse proxy. Keep one Uvicorn worker
per node so local singleflight works reliably. S3 still protects against
cross-node duplication.

Use load-balancer checks against `/healthz` for liveness. Use `/readyz` when
the load balancer should exclude a node with missing AWS configuration.

The current production certificate is valid through October 22, 2026.
Certificate renewal must be automated or completed manually before that date;
the Caddy template deliberately uses explicit certificate paths so the two
nodes can serve the same hostname behind the load balancer.
