import argparse
import csv
import sys
import tomllib
from contextlib import closing
from pathlib import Path

from hdbcli import dbapi


def load_system(name: str) -> dict:
    try:
        with Path("systems.toml").open("rb") as file:
            systems = tomllib.load(file)
    except (OSError, UnicodeError, tomllib.TOMLDecodeError):
        raise ValueError("Não foi possível ler systems.toml. Verifique o arquivo TOML.") from None

    if name not in systems:
        raise ValueError("Sistema não cadastrado em systems.toml.")
    system = systems[name]
    if not isinstance(system, dict):
        raise ValueError("A configuração do sistema deve ser uma seção TOML.")
    for field in ("host", "user", "password"):
        value = system.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"O campo {field} deve ser um texto não vazio.")
    port = system.get("port")
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("O campo port deve ser um inteiro entre 1 e 65535.")
    return {
        "address": system["host"],
        "port": port,
        "user": system["user"],
        "password": system["password"],
    }


def run_query(system: dict, query: str) -> None:
    try:
        connection = dbapi.connect(**system)
    except dbapi.Error:
        raise ValueError("Não foi possível conectar ao HANA. Verifique rede e credenciais.") from None

    with closing(connection):
        with closing(connection.cursor()) as cursor:
            cursor.execute(query)
            if cursor.description is None:
                raise ValueError("A instrução SQL não retornou colunas. Utilize uma consulta.")
            output = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
            output.writerow(column[0] for column in cursor.description)
            for row in cursor:
                output.writerow("NULL" if value is None else value for value in row)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Executa um arquivo SQL em um sistema HANA cadastrado em systems.toml."
    )
    parser.add_argument("system", help="Nome da seção em systems.toml, por exemplo PRD")
    parser.add_argument("sql_file", type=Path, help="Arquivo UTF-8 contendo uma consulta SQL")
    args = parser.parse_args()

    try:
        system = load_system(args.system)
        try:
            query = args.sql_file.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            raise ValueError("Não foi possível ler o arquivo SQL como UTF-8.") from None
        if not query.strip():
            raise ValueError("O arquivo SQL está vazio.")
        run_query(system, query)
    except ValueError as error:
        print(f"Erro: {error}", file=sys.stderr)
        raise SystemExit(1) from None
    except dbapi.Error:
        print("Erro: falha na execução/leitura da consulta ou no fechamento dos recursos HANA.",
              file=sys.stderr)
        raise SystemExit(1) from None
