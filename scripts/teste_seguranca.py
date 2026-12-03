"""Auditoria inicial dos cabecalhos HTTP do Zenvix Connect local."""

import requests


URL = "http://127.0.0.1:5000/"
TIMEOUT_SECONDS = 5
HEADERS_TO_CHECK = (
    "Server",
    "Content-Type",
    "Content-Security-Policy",
    "Strict-Transport-Security",
    "X-Content-Type-Options",
    "X-Frame-Options",
    "Referrer-Policy",
    "Permissions-Policy",
)


def main():
    print(f"Verificando cabecalhos HTTP em {URL}\n")

    try:
        # Nao segue redirecionamentos e ignora proxies definidos no ambiente:
        # a verificacao permanece restrita ao endereco local solicitado.
        with requests.Session() as session:
            session.trust_env = False
            response = session.get(
                URL,
                timeout=TIMEOUT_SECONDS,
                allow_redirects=False,
            )
    except requests.exceptions.ConnectionError:
        print(
            "Nao foi possivel conectar ao servidor local. "
            "Confirme se o Zenvix Connect esta em execucao na porta 5000."
        )
        return 1
    except requests.exceptions.Timeout:
        print(
            f"A requisicao ao servidor local excedeu o limite de "
            f"{TIMEOUT_SECONDS} segundos."
        )
        return 1
    except requests.exceptions.RequestException as error:
        print(f"Falha ao consultar o servidor local: {error}")
        return 1

    print(f"Status HTTP: {response.status_code}")
    missing_headers = []

    for header_name in HEADERS_TO_CHECK:
        value = response.headers.get(header_name)
        if value is None:
            print(f"{header_name}: Ausente")
            missing_headers.append(header_name)
        else:
            print(f"{header_name}: {value}")

    if missing_headers:
        print("\nCabecalhos ausentes na resposta:")
        for header_name in missing_headers:
            print(f"- {header_name}")
        print(
            "A ausencia e apenas um resultado desta verificacao inicial; "
            "nao determina, por si so, que exista uma vulnerabilidade."
        )
    else:
        print("\nTodos os cabecalhos solicitados foram encontrados.")

    if response.is_redirect:
        print(
            "\nA resposta local indica redirecionamento; ele nao foi seguido."
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
