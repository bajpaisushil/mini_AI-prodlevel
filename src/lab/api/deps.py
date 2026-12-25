"""What route handlers need: the application's services and the person making the request."""

from typing import Annotated

from fastapi import Depends, Header, Request

from lab.core.errors import Forbidden
from lab.core.types import Principal
from lab.services import Services


def _services(request: Request) -> Services:
    services: Services = request.app.state.services
    return services


ServicesDep = Annotated[Services, Depends(_services)]


def _principal(services: ServicesDep, x_lab_user: Annotated[str | None, Header()] = None) -> Principal:
    """A real deployment would verify a session or token here. Everything after this line would stay the same."""
    return services.users.principal(x_lab_user)


PrincipalDep = Annotated[Principal, Depends(_principal)]


def _operator(principal: PrincipalDep) -> Principal:
    if not principal.operator:
        raise Forbidden("only operators may see evaluations and totals; the user directory marks them")
    return principal


OperatorDep = Annotated[Principal, Depends(_operator)]
