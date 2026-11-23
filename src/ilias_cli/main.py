"""Kommandozeilen-Einstieg der ILIAS-/Moodle-CLI.

Die CLI enthält nur Prompts, Ausgabe und die Abbildung ``IliasError`` ->
Exit-Code. Sämtliche Logik steckt in :mod:`ilias_core`: das Instanz-Register
wählt das Backend (``ilias`` für ``hhn``/``uni-mannheim``, ``moodle`` für
``hs-mannheim``), der Service liefert strukturierte Ergebnisse.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any

import typer

try:  # Typer >= 0.20 bündelt Click als ``typer._click``.
    from typer._click.exceptions import UsageError as _UsageError
except ImportError:  # pragma: no cover - ältere Typer-Versionen
    from click.exceptions import UsageError as _UsageError  # type: ignore[no-redef]

from ilias_core import debuglog
from ilias_core import setup as setup_core
from ilias_core.config import BACKEND_MOODLE, BUILTIN_INSTANCES
from ilias_core.errors import AbortedError, CourseAmbiguousError, IliasError
from ilias_core.models import (
    CourseContentsResult,
    CoursesResult,
    Credentials,
    DownloadResult,
    ErrorResult,
    LoginResult,
    LogoutResult,
    MoodleLoginResult,
    MoodleStatusResult,
    SessionStatus,
    SetupResult,
)
from ilias_core.secrets import Secret
from ilias_core.version import __version__
from ilias_core.service import Service, open_service

from . import output, prompts

app = typer.Typer(
    help=(
        "ILIAS-/Moodle-CLI: Login, Status, Logout (ILIAS und Moodle), "
        "Kurse und Kursinhalt (ILIAS und Moodle)."
    ),
    no_args_is_help=True,
    add_completion=False,
)

def _version_callback(value: bool) -> None:
    if value:
        typer.echo(__version__)
        raise typer.Exit()


@app.callback()
def _root(
    version: bool = typer.Option(
        None,
        "--version",
        callback=_version_callback,
        is_eager=True,
        help="Version ausgeben und beenden.",
    ),
) -> None:
    """Gemeinsame Optionen; die eigentlichen Befehle stehen unten."""


JSON_OPTION = typer.Option(False, "--json", help="Maschinenlesbare JSON-Ausgabe.")
INSTANCE_OPTION = typer.Option(
    None,
    "--instance",
    "-i",
    help=(
        "Instanz-Profil (eingebaut: "
        + ", ".join(sorted(BUILTIN_INSTANCES))
        + "; sonst `instance` aus config.toml, Default hhn)."
    ),
)
DEBUG_OPTION = typer.Option(
    False,
    "--debug",
    help=(
        "Sicheres Debug-Log auf stderr: nur URLs (ohne Query-Werte), Statuscodes "
        "und Formularfeld-Namen. Nie Werte, Passwörter, Tokens oder Cookies."
    ),
)


# ---------------------------------------------------------------- Hilfen
def _stdout_is_tty() -> bool:
    try:
        return bool(sys.stdout.isatty())
    except Exception:  # noqa: BLE001 - geschlossene/ersetzte Streams
        return False


def _json_output(explicit: bool) -> bool:
    """JSON bei ``--json`` oder wenn stdout kein Terminal ist (INTERFACE.md §2)."""

    return explicit or not _stdout_is_tty()


def _fail(command: str, exc: IliasError, json_output: bool, service: Service | None) -> typer.Exit:
    """Fehler melden: JSON auf stdout (maschinenlesbar), Text auf stderr."""

    result = ErrorResult(
        command=command,
        error_code=exc.code,
        error_type=type(exc).__name__,
        message=exc.message or str(exc),
        exit_code=exc.exit_code,
        hint=exc.hint,
        instance=service.instance.key if service else None,
        lms=service.instance.lms if service else None,
        candidates=exc.candidates,
    )
    if json_output:
        output.print_json(result.to_json_dict())
    output.print_error(result.message, exc.hint)
    return typer.Exit(code=exc.exit_code)


def _run(
    command: str,
    json_output: bool,
    instance: str | None,
    debug: bool,
    op: Callable[[Service], Any],
) -> tuple[Service, Any]:
    """Instanz auflösen, Operation ausführen, Fehler -> Exit-Code (INTERFACE.md §3).

    Unerwartete Ausnahmen werden nur mit ihrem Typnamen gemeldet: ein Traceback
    könnte Werte lokaler Variablen (Passwort, Token) enthalten (A1).
    """

    if debug:
        debuglog.enable()
    service: Service | None = None
    try:
        service = open_service(instance)
        debuglog.debug(
            "Instanz %s, lms=%s, auth=%s, base_url=%s",
            service.instance.key,
            service.instance.lms,
            service.instance.auth,
            debuglog.redact_url(service.instance.base_url),
        )
        return service, op(service)
    except typer.Exit:
        raise
    except IliasError as exc:
        raise _fail(command, exc, json_output, service) from None
    except KeyboardInterrupt:  # pragma: no cover
        raise typer.Exit(code=130) from None
    except typer.Abort:
        raise _fail(command, AbortedError(), json_output, service) from None
    except Exception as exc:  # noqa: BLE001 - bewusst: nie einen Traceback ausgeben
        raise _fail(
            command, IliasError(f"Unerwarteter Fehler: {type(exc).__name__}"), json_output, service
        ) from None


def _is_moodle(service: Service) -> bool:
    return service.instance.lms == BACKEND_MOODLE


def _choose_kurs(exc: CourseAmbiguousError) -> int | None:
    """Bei mehreren Treffern im TTY nummeriert auswählen; sonst Fehler weiterreichen."""

    if not exc.candidates or not sys.stdin.isatty():
        return None
    return prompts.ask_choice(exc.candidates)


# ---------------------------------------------------------------- Befehle
@app.command()
def login(
    json_output: bool = JSON_OPTION,
    instance: str | None = INSTANCE_OPTION,
    browser: bool = typer.Option(
        False,
        "--browser",
        help=(
            "Nur ILIAS: Login in einem sichtbaren Browser; nur ILIAS-Cookies werden übernommen. "
            "Vorher: `uv sync --extra browser && uv run playwright install chromium`."
        ),
    ),
    username: str | None = typer.Option(
        None, "--username", help="Benutzername (sonst interaktive Abfrage)."
    ),
    debug: bool = DEBUG_OPTION,
) -> None:
    """Meldet sich an (ILIAS: OIDC/Keycloak oder SAML/Shibboleth; Moodle: Webservice-Token)."""

    json_output = _json_output(json_output)

    def op(service: Service) -> Any:
        backend = service.backend
        if browser:
            if _is_moodle(service):
                raise IliasError(
                    "--browser gibt es nur für ILIAS-Instanzen.",
                    hint="Für Moodle reicht `ilias login --instance hs-mannheim`.",
                )
            return backend.login_with_browser()
        label = getattr(service.instance, "username_label", "Benutzername")
        user = username or prompts.ask_username(label)
        password = prompts.ask_password()
        otp_callback = prompts.ask_totp if backend.uses_totp else None
        return service.login(Credentials(username=user, password=Secret(password)), otp_callback)

    _, result = _run("login", json_output, instance, debug, op)
    if isinstance(result, MoodleLoginResult):
        if json_output:
            output.print_json(result.to_json_dict())
        else:
            output.print_moodle_login(result)
        return
    assert isinstance(result, LoginResult)
    if json_output:
        output.print_json(result.to_dict())
    else:
        output.print_login(result)


@app.command()
def setup(
    list_instances: bool = typer.Option(
        False, "--list", help="Verfügbare Instanzen anzeigen (kein Login)."
    ),
    filter_text: str | None = typer.Option(
        None,
        "--filter",
        help=(
            "Instanz-Liste filtern (case-insensitiver Teilstring); gilt für `--list` "
            "und für die interaktive Auswahl."
        ),
    ),
    instance: str | None = INSTANCE_OPTION,
    username: str | None = typer.Option(
        None, "--username", help="Benutzername (sonst aus config.toml oder Abfrage)."
    ),
    json_output: bool = JSON_OPTION,
    debug: bool = DEBUG_OPTION,
) -> None:
    """Erst-Einrichtung: Instanz wählen, anmelden und Session speichern (Spec §3)."""

    json_output = _json_output(json_output)
    if list_instances:
        infos = setup_core.list_instances(filter_text)
        if json_output:
            output.print_json({"instances": [info.to_json_dict() for info in infos]})
        else:
            output.print_instances(infos)
        return

    try:
        result = _setup_run(instance, username, json_output, debug, filter_text)
    except typer.Exit:
        raise
    except IliasError as exc:
        raise _fail("setup", exc, json_output, None) from None
    except typer.Abort:
        raise _fail("setup", AbortedError(), json_output, None) from None
    except KeyboardInterrupt:
        raise _fail("setup", AbortedError(), json_output, None) from None
    except Exception as exc:  # noqa: BLE001
        raise _fail(
            "setup", IliasError(f"Unerwarteter Fehler: {type(exc).__name__}"), json_output, None
        ) from None
    if json_output:
        output.print_json(result.to_json_dict())
    else:
        output.print_setup(result)


_NO_TTY_HINT = (
    "Ohne Terminal: `ilias setup --instance <name> --username <name>` "
    "und Passwort (+ Code) zeilenweise über stdin"
)


def _setup_run(
    instance: str | None,
    username: str | None,
    json_output: bool,
    debug: bool,
    filter_text: str | None = None,
) -> SetupResult:
    """Geführte Erst-Einrichtung (Spec §3): Instanz, Benutzername, Passwort, Login, Config-Merge."""

    from ilias_core.errors import ConfigError

    if debug:
        debuglog.enable()
    interactive = sys.stdin.isatty()

    if instance is None:
        if not interactive:
            raise ConfigError(
                "Ohne Terminal muss die Instanz mit --instance angegeben werden.",
                hint=_NO_TTY_HINT,
            )
        instance = prompts.choose_instance(setup_core.list_instances(filter_text))

    service = open_service(instance)
    debuglog.debug(
        "Instanz %s, lms=%s, auth=%s, base_url=%s",
        service.instance.key,
        service.instance.lms,
        service.instance.auth,
        debuglog.redact_url(service.instance.base_url),
    )
    user = username
    if not user:
        stored = setup_core.stored_username(service.key)
        if not interactive:
            if not stored:
                raise ConfigError(
                    "Kein Benutzername bekannt.",
                    hint=(
                        f"Ohne Terminal: `ilias setup --instance {service.key} --username <name>` "
                        "und Passwort (+ Code) zeilenweise über stdin"
                    ),
                )
            user = stored
        else:
            user = prompts.ask_username(service.instance.username_label, default=stored)

    password = prompts.ask_password()
    otp_callback = prompts.ask_totp if service.backend.uses_totp else None
    service.login(Credentials(username=user, password=Secret(password)), otp_callback)
    config_file = setup_core.merge_config(service.key, user)
    return SetupResult(
        instance=service.key,
        lms=service.instance.lms,
        username=user,
        config_path=str(config_file),
    )


@app.command()
def status(
    json_output: bool = JSON_OPTION,
    instance: str | None = INSTANCE_OPTION,
    debug: bool = DEBUG_OPTION,
) -> None:
    """Prüft die gespeicherte Session (Exit 2: keine Session, Exit 3: abgelaufen)."""

    json_output = _json_output(json_output)
    _, result = _run("status", json_output, instance, debug, lambda service: service.status())
    if isinstance(result, MoodleStatusResult):
        if json_output:
            output.print_json(result.to_json_dict())
        else:
            output.print_moodle_status(result)
        return
    assert isinstance(result, SessionStatus)
    if json_output:
        output.print_json(result.to_dict())
    else:
        output.print_status(result)


@app.command()
def logout(
    json_output: bool = JSON_OPTION,
    instance: str | None = INSTANCE_OPTION,
    debug: bool = DEBUG_OPTION,
) -> None:
    """Löscht die gespeicherte Session bzw. den Token der Instanz (lokal)."""

    json_output = _json_output(json_output)
    service, result = _run("logout", json_output, instance, debug, lambda s: s.logout())
    assert isinstance(result, LogoutResult)
    if _is_moodle(service):
        if json_output:
            output.print_json(result.to_json_dict())
        else:
            output.print_moodle_logout(result)
        return
    if json_output:
        output.print_json(
            {"ok": True, "session_removed": result.token_removed, "instance": result.instance}
        )
    else:
        output.print_logout(result.token_removed)


@app.command()
def courses(
    json_output: bool = JSON_OPTION,
    instance: str | None = INSTANCE_OPTION,
    debug: bool = DEBUG_OPTION,
) -> None:
    """Eigene Kurse auflisten (ID, Kurzname, Name, Semester). ILIAS und Moodle."""

    json_output = _json_output(json_output)
    _, result = _run("courses", json_output, instance, debug, lambda service: service.courses())
    assert isinstance(result, CoursesResult)
    if json_output:
        output.print_json(result.to_json_dict())
    else:
        output.print_courses(result)


@app.command()
def ls(
    kurs: str = typer.Argument(..., help="Kurs-ID oder Teilstring von Kurzname/Name."),
    instance: str | None = INSTANCE_OPTION,
    depth: int | None = typer.Option(
        None,
        "--depth",
        "-d",
        help="Baumtiefe: 1=Abschnitte, 2=+Module, 3=+Dateien/erste Ordnerebene, … (Default: alles).",
    ),
    json_output: bool = JSON_OPTION,
    debug: bool = DEBUG_OPTION,
) -> None:
    """Inhalt eines Kurses als Baum (Abschnitte, Module, Dateien). ILIAS und Moodle."""

    json_output = _json_output(json_output)
    if depth is not None and depth < 1:
        raise typer.BadParameter("--depth muss mindestens 1 sein.")

    def op(service: Service) -> CourseContentsResult:
        try:
            return service.ls(kurs, depth)
        except CourseAmbiguousError as exc:
            selected = _choose_kurs(exc)
            if selected is None:
                raise
            return service.ls(str(selected), depth)

    _, result = _run("ls", json_output, instance, debug, op)
    assert isinstance(result, CourseContentsResult)
    if json_output:
        output.print_json(result.to_json_dict())
    else:
        output.print_contents(result)


@app.command()
def download(
    kurs: str = typer.Argument(..., help="Kurs-ID, Kursnummer oder Teilstring des Namens (wie bei `ls`)."),
    pfad: str | None = typer.Argument(
        None,
        help="Optional: ref_id einer Datei oder Pfad im Kurs, z. B. 'Übungsblätter' oder 'Übungsblätter/Blatt 2'.",
    ),
    out: str = typer.Option(".", "--out", "-o", help="Zielordner; darin entsteht ein Ordner pro Kurs."),
    dry_run: bool = typer.Option(False, "--dry-run", "-n", help="Nur anzeigen, was geladen würde."),
    force: bool = typer.Option(False, "--force", help="Auch unveränderte Dateien neu laden."),
    confirm: bool = typer.Option(
        False,
        "--confirm",
        "--yes",
        help="Bestätigung für Agenten (ohne TTY); im Terminal fragt das Tool [j/N].",
    ),
    instance: str | None = INSTANCE_OPTION,
    json_output: bool = JSON_OPTION,
    debug: bool = DEBUG_OPTION,
) -> None:
    """Dateien eines Kurses herunterladen (F5), nur neue/geänderte. Derzeit nur ILIAS.

    Im Terminal erscheinen Kurs, Zielordner und Dateianzahl, danach die Frage
    ``Download verbindlich? [j/N]`` auf stderr. Erst nach ``j`` wird geschrieben.
    Ohne TTY bricht der Befehl ohne ``--confirm`` vor dem ersten Schreibzugriff ab.
    Exit 0: alles geladen oder aktuell. Exit 1: abgebrochen oder Datei verweigert.
    """

    json_output = _json_output(json_output)
    interactive = sys.stdin.isatty()
    approved = confirm
    progress = None if json_output else output.print_download_progress

    def op(service: Service) -> DownloadResult:
        selected = kurs
        try:
            plan = service.download(
                selected, pfad, out_dir=out, dry_run=True, force=force, progress=None
            )
        except CourseAmbiguousError as exc:
            chosen = _choose_kurs(exc)
            if chosen is None:
                raise
            selected = str(chosen)
            plan = service.download(
                selected, pfad, out_dir=out, dry_run=True, force=force, progress=None
            )
        if dry_run:
            return plan
        output.print_download_plan(plan)
        if not approved:
            if not interactive:
                raise AbortedError(
                    "Abgebrochen: keine Bestätigung ohne Terminal.",
                    hint=(
                        "Für Agenten `--confirm` (oder `--yes`) ergänzen. "
                        "Es wurde nichts geschrieben."
                    ),
                )
            if not prompts.ask_yes_no("Download verbindlich?"):
                output.print_download_declined()
                raise typer.Exit(code=0)
        return service.download(
            selected, pfad, out_dir=out, dry_run=False, force=force, progress=progress
        )

    _, result = _run("download", json_output, instance, debug, op)
    assert isinstance(result, DownloadResult)
    if json_output:
        output.print_json(result.to_json_dict())
    else:
        output.print_download(result)
    if not result.ok:
        raise typer.Exit(code=1)


def _usage_command(exc: BaseException) -> str:
    """Befehlsname für die JSON-Fehlerform (``ls``, ``courses``, …)."""

    ctx = getattr(exc, "ctx", None)
    if ctx is not None:
        info = getattr(ctx, "info_name", None)
        if info and info != "-":
            return str(info)
        name = getattr(getattr(ctx, "command", None), "name", None)
        if name:
            return str(name)
    for token in sys.argv[1:]:
        if not token.startswith("-"):
            return token
    return ""


def _usage_failure(exc: BaseException, json_output: bool) -> int:
    """Usage-/Subparser-Fehler melden; mit JSON genau ein Objekt auf stdout."""

    try:
        message = exc.format_message()  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001 - fremde Exception-Typen
        message = str(exc)
    if not message:
        message = "Ungültige Aufrufparameter."
    exit_code = int(getattr(exc, "exit_code", 2) or 2)
    if json_output:
        result = ErrorResult(
            command=_usage_command(exc),
            error_code="usage_error",
            error_type=type(exc).__name__,
            message=message,
            exit_code=exit_code,
            hint="`ilias <befehl> --help` zeigt die erwarteten Argumente.",
        )
        output.print_json(result.to_json_dict())
        output.print_error(message, result.hint)
    else:
        try:
            exc.show()  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001 - Notfall ohne Usage-Formatierung
            output.print_error(message)
    return exit_code


def main() -> None:
    """Entry-Point (``ilias``). Fängt Core-Fehler und setzt den Exit-Code."""

    json_output = _json_output("--json" in sys.argv[1:])
    try:
        result = app(standalone_mode=False)
    except _UsageError as exc:
        raise SystemExit(_usage_failure(exc, json_output)) from None
    except IliasError as exc:
        if json_output:
            output.print_json(
                ErrorResult(
                    command=_usage_command(exc),
                    error_code=exc.code,
                    error_type=type(exc).__name__,
                    message=exc.message or str(exc),
                    exit_code=exc.exit_code,
                    hint=exc.hint,
                ).to_json_dict()
            )
        output.print_error(str(exc))
        raise SystemExit(exc.exit_code) from exc
    except (KeyboardInterrupt, typer.Abort):
        output.print_error("Abgebrochen.")
        raise SystemExit(130 if isinstance(sys.exc_info()[1], KeyboardInterrupt) else 1) from None
    except BrokenPipeError:
        raise SystemExit(0) from None
    if isinstance(result, int) and result != 0:
        raise SystemExit(result)


if __name__ == "__main__":  # pragma: no cover
    main()
