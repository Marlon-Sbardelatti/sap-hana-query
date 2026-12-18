# hana-query

Executa uma consulta SQL em um sistema SAP HANA e imprime colunas e linhas
no terminal.

## Preparação

Requisitos: Python 3.13+, `uv` e acesso de rede ao banco (VPN, se necessária).

Na raiz deste repositório:

```sh
uv sync
cp systems.example.toml systems.toml
chmod 600 systems.toml
```

Edite `systems.toml` com os dados reais. Cada seção representa um sistema:

```toml
[PRD]
host = "hana-prd.example.invalid"
port = 30015
user = "READ_ONLY_USER"
password = 'SUBSTITUA_A_SENHA'
```

Use a porta SQL fornecida pelo administrador para o banco/tenant correto;
as portas do exemplo são fictícias. Os nomes dos sistemas diferenciam
maiúsculas de minúsculas. Para adicionar outro sistema, crie outra seção.

Para sistemas que exigem `CDS_CLIENT`, como o W4P para consultar
`/AB4/CWS_GHQ_CE_FC_MONI_D`, adicione à seção correspondente:

```toml
cds_client = "100"
```

O campo é opcional e deve ser um texto com exatamente três dígitos de `0` a `9`.
Quando presente, o programa executa `SET 'CDS_CLIENT' = '100'` (com o valor
configurado) na mesma conexão, antes da consulta. Se o `SET` falhar, a consulta
não é executada. Sistemas sem o campo mantêm o comportamento anterior.

## Uso

Crie um arquivo UTF-8, por exemplo `consulta.sql`:

```sql
SELECT CURRENT_TIMESTAMP AS AGORA FROM DUMMY;
```

Execute a partir da pasta que contém `systems.toml`:

```sh
uv run hana-query PRD consulta.sql
uv run hana-query QAS consulta.sql
uv run hana-query S4P consulta.sql --log consulta.log
uv run hana-query --help
```

Após ativar o ambiente virtual do projeto, também pode usar diretamente
`hana-query PRD consulta.sql`. Caminhos relativos do SQL são resolvidos a
partir do diretório atual. Use nomes qualificados, como `"SCHEMA"."TABELA"`,
para consultar um schema diferente do padrão do usuário.

As colunas são separadas por tabulações; textos com tabulações ou quebras
de linha recebem aspas. `NULL` representa valores nulos. Decimais mantêm
sua precisão. O resultado é impresso linha a linha, sem carregar todas as
linhas em uma lista; um resultado vazio imprime somente o cabeçalho.

O código de saída é `0` no sucesso, `1` em falhas de configuração,
arquivo ou banco e `2` para argumentos inválidos. Erros vão para stderr,
sem imprimir credenciais, SQL ou mensagens brutas do driver. Se ocorrer
falha durante a leitura, a saída pode conter um resultado parcial.

Com `--log arquivo.log`, os resultados e as mensagens de erro da execução
também são gravados no arquivo em UTF-8, mantendo a saída no terminal.
O arquivo é criado se não existir; novas execuções acrescentam conteúdo,
sem apagar o anterior. A pasta de destino precisa existir. Erros de argumentos
e ajuda ficam somente no terminal; falhas de E/S no log são reportadas no terminal
com código de saída `1`.

As execuções no log são separadas por uma linha em branco. Após cada consulta,
o arquivo recebe uma linha como `Tempo da consulta: 0.237 s`, sem alterar a
saída do terminal. O tempo inclui execução, transferência, leitura e escrita
dos resultados, mas exclui conexão, configuração de `CDS_CLIENT` e fechamento
dos recursos. Se a execução ou leitura falhar, registra o tempo até a falha;
falhas anteriores ao envio da consulta não recebem duração.

## Cuidados

- **Use um usuário com permissão somente de leitura.** O script envia o SQL
  ao banco sem filtrar comandos; não é uma barreira contra escrita.
  Uma instrução sem resultado é reportada somente depois de executada.
- `systems.toml` contém senhas em texto e é ignorado pelo Git.
  Restrinja permissões com `chmod 600` e não compartilhe o arquivo.
- Não desative validação de certificados para contornar falhas de conexão.
  Esta versão usa o padrão de conexão do coletor, sem opções adicionais
  de TLS, certificados ou autenticação.
- Não há limite automático de linhas. Restrinja consultas grandes no próprio SQL.
- A saída pode conter dados sensíveis; tome cuidado ao copiá-la ou redirecioná-la.
  O mesmo vale para os arquivos gerados por `--log`; restrinja o acesso a eles.

## Testes

Sem conexão com banco real e sem dependências extras de teste:

```sh
uv run python -m unittest discover -s tests -v
```
