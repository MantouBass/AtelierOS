"""Shared provider credential names, safe to import before backend startup."""
LEGACY_CREDENTIAL_ENV_FIELDS = frozenset({
    'DASHSCOPE_API_KEY', 'ALIBABA_CLOUD_ACCESS_KEY_ID',
    'ALIBABA_CLOUD_ACCESS_KEY_SECRET', 'KLING_ACCESS_KEY', 'KLING_SECRET_KEY',
    'VIDU_API_KEY', 'MULEROUTER_API_KEY',
})
PROVIDER_CREDENTIAL_ENV_FIELDS = LEGACY_CREDENTIAL_ENV_FIELDS | {
    'ARK_API_KEY', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'GEMINI_API_KEY',
    'GOOGLE_API_KEY', 'MULERUN_TOKEN',
}


def clear_provider_environment(environment):
    """Only the portable blank test profile opts into this isolation."""
    for name in list(environment):
        upper = name.upper()
        if (upper in PROVIDER_CREDENTIAL_ENV_FIELDS
                or upper.endswith(('_API_KEY', '_SECRET', '_SECRET_KEY', '_ACCESS_KEY',
                                   '_ACCESS_KEY_ID', '_ACCESS_KEY_SECRET', '_TOKEN'))
                or upper in ('OPENAI_API_BASE', 'DASHSCOPE_API_BASE')):
            environment.pop(name, None)
