"""One HTTP assertion surface for the pre-migration WSGI and ASGI apps."""
from types import SimpleNamespace
from urllib.parse import urlparse

import httpx

ORIGIN = "https://edge.ai.msheriff.com"


def config_for(app):
    return app.config if hasattr(app, "config") else app.state.config


def extensions_for(app):
    return app.extensions if hasattr(app, "extensions") else app.state.services


class Response:
    def __init__(self, response):
        self.response = response
        self.status_code = response.status_code
        self.headers = response.headers

    @property
    def json(self):
        return self.response.json()

    def get_data(self, as_text=False):
        return self.response.text if as_text else self.response.content


class WebClient:
    def __init__(self, app):
        if hasattr(app, "wsgi_app"):
            self.client = httpx.Client(
                transport=httpx.WSGITransport(app=app), base_url=ORIGIN,
                follow_redirects=False,
            )
        else:
            from starlette.testclient import TestClient
            self.client = TestClient(
                app, base_url=ORIGIN, raise_server_exceptions=False,
                follow_redirects=False, client=("127.0.0.1", 12345),
            )

    def request(self, method, route, base_url=ORIGIN, **kwargs):
        if "data" in kwargs and isinstance(kwargs["data"], (str, bytes)):
            kwargs["content"] = kwargs.pop("data")
        return Response(self.client.request(method, base_url + route, **kwargs))

    def get(self, route, **kwargs):
        return self.request("GET", route, **kwargs)

    def post(self, route, **kwargs):
        return self.request("POST", route, **kwargs)

    def set_cookie(self, key, value, domain=None):
        self.client.cookies.set(
            key, value, domain=domain or urlparse(ORIGIN).hostname, path="/",
        )

    def get_cookie(self, key, domain=None):
        for cookie in self.client.cookies.jar:
            if cookie.name == key and (not domain or cookie.domain == domain):
                return SimpleNamespace(value=cookie.value)
        return None

    def delete_cookie(self, key):
        for cookie in list(self.client.cookies.jar):
            if cookie.name == key:
                self.client.cookies.delete(key, cookie.domain, cookie.path)

    def close(self):
        self.client.close()


def client_for(app):
    return WebClient(app)
