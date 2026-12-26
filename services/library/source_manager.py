from dataclasses import dataclass, field
from pathlib import Path

from config import ConfigLoader



@dataclass
class LibrarySource:

    id: str

    name: str

    enabled: bool

    type: str

    path: str

    # Empty tuple skips the whole file. Otherwise only these members are in
    # the Library. Share the index across overlapping folders during a scan.
    rom_choices: dict = field(default_factory=dict, repr=False, compare=False)


def rom_choices(config):
    result = {}
    for source in config.get('library', {}).get('sources', ()):
        if not source.get('enabled') or not source.get('rom_choices'):
            continue
        root = Path(source['path']).expanduser().resolve()
        for relative, members in source['rom_choices'].items():
            path = str(root / relative)
            chosen = tuple(members)
            if result.setdefault(path, chosen) != chosen:
                raise ValueError('Overlapping game folders have conflicting import choices.')
    return result


class SourceManager:


    def __init__(self, config=None):

        self.config = ConfigLoader().load() if config is None else config



    def sources(self):

        result = []
        choices = rom_choices(self.config)


        for source in self.config.get("library", {}).get("sources", []):


            result.append(

                LibrarySource(

                    id=source["id"],

                    name=source["name"],

                    enabled=source["enabled"],

                    type=source["type"],

                    path=source["path"],
                    rom_choices=choices,

                )

            )


        return result
