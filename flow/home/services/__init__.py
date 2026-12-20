"""Explicit service-action registration for Home's API."""


class Registry:
    def __init__(self):
        self._services = {}

    def register(self, service):
        for name in service.METHODS:
            if name in self._services:
                raise ValueError(f"service action already registered: {name}")
        for name in service.METHODS:
            self._services[name] = service
        return service

    def bind(self, api):
        instances = {}
        routes = {}
        for name, service in self._services.items():
            if service not in instances:
                instances[service] = service(api)
            routes[name] = getattr(instances[service], name)
        api._page_routes = routes

    def dispatch(self, api, name, *args):
        if not hasattr(api, "_page_routes"):
            self.bind(api)
        try:
            route = api._page_routes[name]
        except (AttributeError, KeyError) as exc:
            raise AttributeError(name) from exc
        return route(*args)


SERVICES = Registry()


def call_mutating(api, fn):
    """Run a non-idempotent mutation via `api._call_mutating` when available."""
    method = getattr(api, "_call_mutating", None)
    return method(fn) if callable(method) else api._call(fn)
