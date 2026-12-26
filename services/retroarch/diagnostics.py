from pathlib import Path


class LaunchDiagnostics:
    @staticmethod
    def exited(code, platform='', core='', rom=''):
        """Explain an abnormal exit without assuming which component failed."""
        if not isinstance(code, int) or not code:
            return ''
        reason = f'code {code}' if code > 0 else f'signal {-code}'
        message = f'RetroArch closed unexpectedly ({reason}).'
        if platform != 'platform.arcade':
            return message
        from .core_identity import canonical_libretro_core_identity
        from services.library.import_files import _arcade_index
        try:
            player = canonical_libretro_core_identity(core)
            parts = _arcade_index().get(Path(rom).stem.casefold(), {})
        except (OSError, ValueError, EOFError, TypeError):
            return message
        if player == 'mame' and 'qsound_hle' in parts.get('devices', ()):
            return message + ' Check the MAME game set and qsound_hle.zip (dl-1425.bin).'
        label = 'FinalBurn Neo' if player == 'fbneo' else 'MAME'
        return message + f' Check the {label} game ZIP and any required parent or BIOS files.'

    def explain(self, report):
        if report.get("reasons"):
            return list(report["reasons"])
        messages = []
        if not report["retroarch"]:
            messages.append("RetroArch was not found.")
        if not report["core"]:
            messages.append("Required core is missing.")
        if not report["rom"]:
            messages.append("ROM file does not exist.")
        return messages or ["File prerequisites passed; production presentation and launch checks still apply."]
