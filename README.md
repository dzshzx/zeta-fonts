# zeta-fonts

[Zeta](https://github.com/dzshzx/Zeta) 跨端（Windows / Android）内置可变字体构建仓库。

## 产物：`ZetaSC-VF.ttc`

单文件共享简体中文字形表的 TrueType Collection 可变字体（`wght` 连续轴 `100..900`，含完整 9 档命名实例，不裁剪常用字，完整保留简体字符集）：

| `ttcIndex` | 字体家族名 | 组成 | 特性 |
|---|---|---|---|
| `0` | `Zeta Sans SC` | `Inter v4.1 (opsz=14)` + `Noto Sans SC VF (v2.004)` | 界面与正文比例字体，保留 `tnum` 等宽数字与英文字距 `kern`，中文引号/破折号保留全角 |
| `1` | `Zeta Mono SC` | `Maple Mono Normal NL v7.9` + `Noto Sans SC VF (v2.004)` | 严格 `2:1`（`500:1000` 零额外留白）代码等宽字体，无连字 |

## 构建

需要 Python 3.10+ 与 `fonttools`：

```sh
uv venv .venv && uv pip install --python .venv/bin/python fonttools
.venv/bin/python build.py
```

脚本按固定 SHA-256 下载并校验三份上游字体至 `cache/`，在 `dist/` 下生成 `ZetaSC-VF.ttc` 与 `SHA256SUMS.txt`。

## 许可证

所有上游字体与衍生产物均按 **SIL Open Font License 1.1**（见 [LICENSE](LICENSE)）发布：

- **Noto Sans CJK SC** (`v2.004`, Adobe / Google) — SIL OFL 1.1
- **Inter** (`v4.1`, Rasmus Andersson) — SIL OFL 1.1
- **Maple Mono Normal NL** (`v7.9`, subf) — SIL OFL 1.1
