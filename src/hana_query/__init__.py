import argparse
import csv
import sys
import time
import tomllib
from contextlib import ExitStack, closing
from pathlib import Path
from typing import TextIO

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
    if "cds_client" in system:
        client = system["cds_client"]
        if (
            not isinstance(client, str) or len(client) != 3
            or not client.isascii() or not client.isdecimal()
        ):
            raise ValueError("O campo cds_client deve ser um texto com três dígitos de 0 a 9.")
    return {
        "address": system["host"],
        "port": port,
        "user": system["user"],
        "password": system["password"],
        **({"cds_client": client} if "cds_client" in system else {}),
    }


def run_query(system: dict, query: str, log: TextIO | None = None) -> None:
    system = system.copy()
    client = system.pop("cds_client", None)
    try:
        connection = dbapi.connect(**system)
    except dbapi.Error:
        raise ValueError("Não foi possível conectar ao HANA. Verifique rede e credenciais.") from None

    with closing(connection):
        with closing(connection.cursor()) as cursor:
            if client is not None:
                cursor.execute(f"SET 'CDS_CLIENT' = '{client}'")
            start = time.perf_counter()
            try:
                cursor.execute(query)
                if cursor.description is None:
                    raise ValueError("A instrução SQL não retornou colunas. Utilize uma consulta.")
                outputs = [
                    csv.writer(stream, delimiter="\t", lineterminator="\n")
                    for stream in (sys.stdout, log) if stream is not None
                ]
                columns = [column[0] for column in cursor.description]
                for output in outputs:
                    output.writerow(columns)
                for row in cursor:
                    values = ["NULL" if value is None else value for value in row]
                    for output in outputs:
                        output.writerow(values)
                if log is not None:
                    log.flush()
            finally:
                if log is not None:
                    elapsed = time.perf_counter() - start
                    print(f"Tempo da consulta: {elapsed:.3f} s", file=log)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Executa um arquivo SQL em um sistema HANA cadastrado em systems.toml."
    )
    parser.add_argument("system", help="Nome da seção em systems.toml, por exemplo PRD")
    parser.add_argument("sql_file", type=Path, help="Arquivo UTF-8 contendo uma consulta SQL")
    parser.add_argument(
        "--log", type=Path,
        help="Acrescenta resultados e erros ao arquivo UTF-8, mantendo a saída no terminal",
    )
    args = parser.parse_args()

    try:
        with ExitStack() as stack:
            log = (
                stack.enter_context(args.log.open("a", encoding="utf-8"))
                if args.log else None
            )
            if log is not None and log.tell():
                print(file=log)
            try:
                system = load_system(args.system)
                try:
                    query = args.sql_file.read_text(encoding="utf-8")
                except (OSError, UnicodeError):
                    raise ValueError("Não foi possível ler o arquivo SQL como UTF-8.") from None
                if not query.strip():
                    raise ValueError("O arquivo SQL está vazio.")
                run_query(system, query, log)
            except (ValueError, dbapi.Error) as error:
                message = (
                    str(error) if isinstance(error, ValueError) else
                    "falha na execução/leitura da consulta ou no fechamento dos recursos HANA."
                )
                for stream in (sys.stderr, log):
                    if stream is not None:
                        print(f"Erro: {message}", file=stream)
                raise SystemExit(1) from None
    except OSError:
        print("Erro: falha de E/S ao abrir, escrever ou fechar a saída/log.", file=sys.stderr)
        raise SystemExit(1) from None
