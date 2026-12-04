import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "script"))

import social_buffer as sb  # noqa: E402

UTC = dt.timezone.utc


def post(data, ora="12:30", id_=None):
    return {"id": id_ or data, "data": data, "ora": ora, "titolo": "A o B?",
            "testo_facebook": "fb", "testo_x": "x", "immagine": f"{data}.png"}


def test_ora_italiana_in_utc():
    # Inverno: UTC+1; estate: UTC+2
    assert sb.quando(post("2026-12-11")) == dt.datetime(2026, 12, 11, 11, 30, tzinfo=UTC)
    assert sb.quando(post("2027-07-02")) == dt.datetime(2027, 7, 2, 10, 30, tzinfo=UTC)


def test_carica_solo_i_post_dei_prossimi_giorni():
    adesso = dt.datetime(2026, 12, 7, 6, 0, tzinfo=UTC)
    coda = [post("2026-12-04"), post("2026-12-11"), post("2026-12-15"), post("2026-12-29")]
    scelti = sb.da_caricare(coda, {}, adesso)
    assert [(p["id"], r) for p, r in scelti] == [
        ("2026-12-11", "facebook"), ("2026-12-11", "x")]


def test_non_ricarica_quello_che_e_gia_su_buffer():
    adesso = dt.datetime(2026, 12, 10, 6, 0, tzinfo=UTC)
    caricati = {"2026-12-11": {"facebook": {"buffer": "abc"}}}
    scelti = sb.da_caricare([post("2026-12-11")], caricati, adesso)
    assert [(p["id"], r) for p, r in scelti] == [("2026-12-11", "x")]


def test_non_carica_post_che_escono_tra_pochi_minuti():
    adesso = dt.datetime(2026, 12, 11, 11, 20, tzinfo=UTC)
    assert sb.da_caricare([post("2026-12-11")], {}, adesso) == []


def test_stringhe_graphql_con_a_capo_virgolette_ed_emoji():
    testo = 'Clio o "208"? 🚗\n\nCosta meno'
    s = sb.stringa(testo)
    assert s.startswith('"') and "\\n" in s and '\\"' in s and "🚗" in s
    assert json.loads(s) == testo


def test_senza_chiave_non_fa_niente(monkeypatch, tmp_path, capsys):
    social = tmp_path / "social"
    (social / "coda").mkdir(parents=True)
    domani = (dt.datetime.now(UTC) + dt.timedelta(days=2)).date().isoformat()
    (social / "coda" / "prova.json").write_text(json.dumps({"post": [post(domani)]}))
    monkeypatch.setattr(sb, "SOCIAL", social)
    monkeypatch.setattr(sb, "CARICATI", social / "caricati.json")
    monkeypatch.setattr(sb, "STATO", social / "stato.json")
    monkeypatch.delenv("BUFFER_TOKEN", raising=False)
    assert sb.main() == 0
    assert "manca il segreto BUFFER_TOKEN" in capsys.readouterr().out
    assert not (social / "caricati.json").exists()
    assert json.loads((social / "stato.json").read_text()) == {"chiave": "manca"}


def test_con_la_chiave_controlla_i_canali_anche_senza_post(monkeypatch, tmp_path):
    social = tmp_path / "social"
    (social / "coda").mkdir(parents=True)
    monkeypatch.setattr(sb, "SOCIAL", social)
    monkeypatch.setattr(sb, "CARICATI", social / "caricati.json")
    monkeypatch.setattr(sb, "STATO", social / "stato.json")
    monkeypatch.setenv("BUFFER_TOKEN", "chiave-di-prova")
    monkeypatch.setattr(sb, "canali", lambda token: {"facebook": {"id": "1", "nome": "Autilo"}})
    assert sb.main() == 0
    stato = json.loads((social / "stato.json").read_text())
    assert stato == {"chiave": "funziona", "canali": {"facebook": "Autilo"}, "mancano": ["x"]}
    assert "chiave-di-prova" not in (social / "stato.json").read_text()


def test_crea_la_cartella_social_se_non_c_e(monkeypatch, tmp_path):
    social = tmp_path / "social"  # non esiste ancora: nessun post approvato
    monkeypatch.setattr(sb, "SOCIAL", social)
    monkeypatch.setattr(sb, "CARICATI", social / "caricati.json")
    monkeypatch.setattr(sb, "STATO", social / "stato.json")
    monkeypatch.delenv("BUFFER_TOKEN", raising=False)
    assert sb.main() == 0
    assert (social / "stato.json").exists()
