"""Testes do publicacao_diaria.py. Correr: python -m unittest discover -s tests"""
import contextlib
import datetime
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import publicacao_diaria as pd  # noqa: E402
import versiculo_diario as vd  # noqa: E402

DIA = datetime.date(2026, 12, 21)
AMBIENTE = {"GITHUB_REPOSITORY": "o/r", "GH_TOKEN": "x"}


class TestPublicacaoDiaria(unittest.TestCase):

    def _correr(self, evento: str = "workflow_dispatch", na_janela: bool = True,
                **mock_existe) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as d:
            saida = Path(d) / "out"
            saida.touch()
            with mock.patch.object(pd, "canais_por_publicar", **mock_existe), \
                    mock.patch.dict(os.environ, {"GITHUB_OUTPUT": str(saida), "GITHUB_EVENT_NAME": evento}), \
                    mock.patch.object(pd, "dentro_da_janela", return_value=na_janela), \
                    contextlib.redirect_stdout(io.StringIO()):
                codigo = pd.main(["meditacao"])
            return codigo, saida.read_text(encoding="utf-8")

    def test_canais_independentes(self) -> None:
        existentes = {"publicado-meditacao-telegram-2026-12-21"}
        self.assertEqual(pd.canais_por_publicar("meditacao", DIA, existentes.__contains__),
                         {"telegram": False, "whatsapp": True})
        # Outro conteúdo e outro dia não são afetados.
        for conteudo, dia in (("versiculo", DIA), ("meditacao", DIA + datetime.timedelta(days=1))):
            self.assertEqual(pd.canais_por_publicar(conteudo, dia, existentes.__contains__),
                             {"telegram": True, "whatsapp": True})

    def test_saidas(self) -> None:
        codigo, saida = self._correr(return_value={"telegram": False, "whatsapp": False})
        self.assertEqual(codigo, 0)
        self.assertIn("algum=false\ntelegram=false\nwhatsapp=false\n", saida)
        _, saida = self._correr(return_value={"telegram": False, "whatsapp": True})
        self.assertIn("algum=true\ntelegram=false\nwhatsapp=true\n", saida)

    def test_janela(self) -> None:
        utc = datetime.timezone.utc
        for conteudo, instante, esperado in (
            # Açores: UTC-1 no inverno, UTC+0 no verão.
            ("meditacao", (2026, 12, 21, 8, 12), False),
            ("meditacao", (2026, 12, 21, 8, 13), True),
            ("meditacao", (2026, 12, 21, 21, 59), True),
            ("meditacao", (2026, 12, 21, 22, 0), False),
            ("meditacao", (2026, 12, 22, 3, 0), False),
            ("meditacao", (2027, 7, 1, 7, 12), False),
            ("meditacao", (2027, 7, 1, 7, 13), True),
            # Lisboa: UTC+0 no inverno, UTC+1 no verão.
            ("versiculo", (2027, 1, 5, 13, 59), False),
            ("versiculo", (2027, 1, 5, 14, 0), True),
            ("versiculo", (2027, 7, 1, 13, 0), True),
            ("versiculo", (2027, 1, 6, 2, 0), False),
        ):
            with self.subTest(conteudo=conteudo, instante=instante):
                agora = datetime.datetime(*instante, tzinfo=utc)
                self.assertIs(pd.dentro_da_janela(conteudo, agora), esperado)

    def test_janela_so_limita_execucoes_agendadas(self) -> None:
        pendentes = {"telegram": True, "whatsapp": True}
        for evento, na_janela, algum in (("schedule", False, "false"), ("schedule", True, "true"),
                                         ("workflow_dispatch", False, "true")):
            with self.subTest(evento=evento, na_janela=na_janela):
                codigo, saida = self._correr(evento, na_janela, return_value=pendentes)
                self.assertEqual(codigo, 0)
                self.assertIn(f"algum={algum}\ntelegram={algum}\nwhatsapp={algum}\n", saida)

    def test_api_indisponivel_nao_publica(self) -> None:
        codigo, saida = self._correr(side_effect=OSError("sem rede"))
        self.assertEqual((codigo, saida), (1, ""))

    def test_consulta_api(self) -> None:
        for corpo, esperado in ((b'{"total_count": 1}', True), (b'{"total_count": 0}', False)):
            with mock.patch.dict(os.environ, AMBIENTE), \
                    mock.patch("urllib.request.urlopen", return_value=io.BytesIO(corpo)) as abrir:
                self.assertIs(pd.artefacto_existe("abc"), esperado)
            self.assertIn("/repos/o/r/actions/artifacts?name=abc", abrir.call_args.args[0].full_url)

    def test_consulta_api_repete_e_lanca(self) -> None:
        with mock.patch.dict(os.environ, AMBIENTE), mock.patch.object(pd.time, "sleep"), \
                mock.patch("urllib.request.urlopen", side_effect=OSError("x")) as abrir, \
                contextlib.redirect_stdout(io.StringIO()), self.assertRaises(OSError):
            pd.artefacto_existe("abc")
        self.assertEqual(abrir.call_count, pd.MAX_TENTATIVAS)

    def test_marcar(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            pd.marcar_publicado("telegram", Path(d))
            self.assertTrue((Path(d) / "publicado_telegram.txt").read_text(encoding="utf-8").strip())

    def _versiculo(self, ja_publicado: str, envio_ok: bool = True) -> tuple[mock.Mock, mock.Mock, str]:
        """Corre o versículo publicado com a rede simulada."""
        bot = mock.Mock()
        bot.send_telegram_message.return_value = (envio_ok, None if envio_ok else "erro")
        ambiente = {"TELEGRAM_JA_PUBLICADO": ja_publicado, "TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_CHAT_ID": "c"}
        with tempfile.TemporaryDirectory() as d:
            payload = Path(d) / "whatsapp_msg.txt"
            with mock.patch.dict(sys.modules, {"meditacao_iasdah": bot}), \
                    mock.patch.dict(os.environ, ambiente), \
                    mock.patch.object(vd, "FICHEIRO_WHATSAPP", payload), \
                    mock.patch.object(vd, "gerar_imagem_do_dia", return_value=None), \
                    mock.patch.object(vd.time, "sleep"), \
                    mock.patch.object(pd, "marcar_publicado") as marcar, \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(vd.main(["--data", "2027-01-05"]), 0)
            return bot.send_telegram_message, marcar, payload.read_text(encoding="utf-8")

    def test_versiculo_nao_repete_telegram(self) -> None:
        enviar, marcar, payload = self._versiculo("1")
        enviar.assert_not_called()
        marcar.assert_not_called()
        self.assertTrue(payload.strip())  # o WhatsApp em falta ainda recebe o payload

    def test_versiculo_marca_so_quando_envia(self) -> None:
        enviar, marcar, _ = self._versiculo("0")
        enviar.assert_called_once()
        marcar.assert_called_once_with("telegram")
        _, marcar, _ = self._versiculo("0", envio_ok=False)
        marcar.assert_not_called()


if __name__ == "__main__":
    unittest.main()
