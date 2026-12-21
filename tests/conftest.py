import pytest

from qaagent.agent import AgentConfig, QAAgent
from qaagent.demo.server import serve
from qaagent.drivers import HttpDriver


@pytest.fixture(scope="session")
def buggy_url():
    server, url = serve(fixed=False)
    yield url
    server.shutdown()


@pytest.fixture(scope="session")
def fixed_url():
    server, url = serve(fixed=True)
    yield url
    server.shutdown()


@pytest.fixture(scope="session")
def http_buggy_run(buggy_url):
    return QAAgent(HttpDriver(), AgentConfig()).run(buggy_url + "/")


@pytest.fixture(scope="session")
def http_fixed_run(fixed_url):
    return QAAgent(HttpDriver(), AgentConfig()).run(fixed_url + "/")
