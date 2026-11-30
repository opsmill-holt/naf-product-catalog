"""Infrahub client for the service, configured from the environment.

The service signs in one of two ways:

- with an API token, from INFRAHUB_API_TOKEN (the local instance and the beta deployment);
- with a user name and a password, from INFRAHUB_USERNAME and INFRAHUB_PASSWORD (the public sandbox, where a
  setting of an app is readable by every visitor, so the service uses the public visitor login and holds no secret).

When the token is set, it is used and the user name and password are ignored.
"""

import os
from collections.abc import Mapping
from functools import lru_cache

from infrahub_sdk import Config, InfrahubClient

DEFAULT_ADDRESS = "http://localhost:8100"
TIMEOUT_SECONDS = 30


def build_config(environment: Mapping[str, str]) -> Config:
    address = environment.get("INFRAHUB_ADDRESS") or DEFAULT_ADDRESS
    token = environment.get("INFRAHUB_API_TOKEN")
    if token:
        return Config(address=address, api_token=token, timeout=TIMEOUT_SECONDS)
    username = environment.get("INFRAHUB_USERNAME")
    password = environment.get("INFRAHUB_PASSWORD")
    if username and password:
        return Config(address=address, username=username, password=password, timeout=TIMEOUT_SECONDS)
    raise RuntimeError(
        "Set INFRAHUB_API_TOKEN, or both INFRAHUB_USERNAME and INFRAHUB_PASSWORD, to sign in to Infrahub."
    )


@lru_cache
def get_client() -> InfrahubClient:
    return InfrahubClient(config=build_config(os.environ))


def reset_client() -> None:
    """Forget the client, so that the next request signs in again.

    Called after Infrahub refuses the client's credentials, for example when its session no longer exists after the
    sandbox's Infrahub was restored. Without it, the cached client would keep sending a token that Infrahub refuses.
    """
    get_client.cache_clear()
