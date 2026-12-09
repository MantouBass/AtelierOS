"""Credential-free portable exports. Never inspect the user's credential store."""
import re
from urllib.parse import parse_qsl, urlsplit, urlunsplit


def sensitive_field(name):
    name = re.sub(r'[^a-z0-9]', '', str(name).lower())
    return (name in {'authorization', 'proxyauthorization', 'auth', 'token', 'secret',
                     'credential', 'credentials', 'cookie', 'setcookie', 'signature'}
            or any(part in name for part in ('apikey', 'protectedkey', 'password',
                'accesstoken', 'authtoken', 'apitoken', 'bearertoken', 'refreshtoken',
                'idtoken', 'secretkey', 'apisecret', 'accesskey', 'clientsecret')))


def redact_credentials(value):
    if isinstance(value, dict):
        return {key: '' if sensitive_field(key) else redact_credentials(item)
                for key, item in value.items()}
    if isinstance(value, list):
        return [redact_credentials(item) for item in value]
    if isinstance(value, str):
        if re.match(r'^\s*(Bearer|Basic)\s+\S+\s*$', value, re.I):
            return ''
        if value[:8].lower().startswith(('http://', 'https://')):
            try:
                parsed = urlsplit(value)
                if parsed.username or parsed.password or any(
                    sensitive_field(key) or key.lower() in {'key', 'sig', 'x-amz-signature', 'x-goog-signature'}
                    for key, _ in parse_qsl(parsed.query, keep_blank_values=True)
                ):
                    host = parsed.hostname or ''
                    if ':' in host:
                        host = '[' + host + ']'
                    return urlunsplit((parsed.scheme, host + (':' + str(parsed.port) if parsed.port else ''),
                                       parsed.path, '', ''))
            except ValueError:
                # Malformed URLs must not bypass export sanitisation.
                return ''
    return value
