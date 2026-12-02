# Bundled Markdown parser

The protocol validator uses the block parser from `markdown-it-py`. These
sources ship with the skill so the validator can run without `pip` or a network
connection. The validator is supported on Python 3.10 and later.

| Package | Official wheel and SHA-256 | Licences |
| --- | --- | --- |
| `markdown-it-py` 4.3.0 | [`markdown_it_py-4.3.0-py3-none-any.whl`](https://pypi.org/project/markdown-it-py/4.3.0/#files) `7aa1511a46c39138de78d9eba92ce47e63124d8003fc98b3a351909e04239efa` | [MIT](markdown_it/LICENSE), [upstream markdown-it MIT](markdown_it/LICENSE.markdown-it) |
| `mdurl` 0.1.2 | [`mdurl-0.1.2-py3-none-any.whl`](https://pypi.org/project/mdurl/0.1.2/#files) `84008a41e51615a49fc9966191ff91509e3c40b939176e643fd50a5c2196b8f8` | [MIT](mdurl/LICENSE) |

PyPI's publishing attestation for `markdown-it-py` 4.3.0 identifies commit
[`d504583a458edfa399ee800074244fceec288862`](https://github.com/executablebooks/markdown-it-py/tree/d504583a458edfa399ee800074244fceec288862).
The `mdurl` source is tagged [`0.1.2`](https://github.com/executablebooks/mdurl/tree/0.1.2).

The package directories and MIT notices were extracted from the wheels after
verification of both SHA-256 digests. Imports to `markdown_it` and `mdurl`
within the bundled sources were changed to relative imports. The optional
`linkify_it` import in `markdown_it/main.py` was disabled.
