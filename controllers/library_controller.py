from services.library import LibraryService
from services.library.bulk_import import BulkImporter
from services.library.import_sources import ImportSourceStore


class LibraryController:


    def __init__(
        self,
        rvdb_resolver=None,
        bulk_importer=None,
        import_source_store=None,
        library_enabled=True,
        load_on_start=True,
    ):

        self.library = LibraryService(
            rvdb_resolver=rvdb_resolver
        )

        self.bulk_importer = (
            bulk_importer
            if bulk_importer is not None
            else BulkImporter(
                rvdb_resolver=rvdb_resolver
            )
        )

        self.import_source_store = (
            import_source_store
            if import_source_store is not None
            else ImportSourceStore()
        )

        self.library_enabled = library_enabled
        if library_enabled and load_on_start:
            self.library.load()


    def get_games(self):

        return self.library.get_games()


    def bulk_import(
        self,
        directory,
        *,
        source_id="bulk-import",
        source_name="Bulk Import",
    ):

        self._require_library()
        # Non-interactive callers cannot override a choice made in Add games.
        options = {}
        if isinstance(self.bulk_importer, BulkImporter) and isinstance(self.import_source_store, ImportSourceStore):
            from services.library.source_manager import rom_choices
            options['rom_choices'] = rom_choices(self.import_source_store.loader.load())
        discovered = (
            self.bulk_importer
            .import_directory(
                directory,
                source_id=source_id,
                source_name=source_name,
                **options,
            )
        )

        persisted = (
            self.import_source_store
            .persist_directory(
                discovered.source.path,
                source_id=source_id,
                source_name=source_name,
            )
        )

        merged = self.library.merge_bulk_import(
            discovered
        )

        return {
            "discovered": discovered,
            "added": merged["added"],
            "added_count": merged["added_count"],
            "skipped_count": merged["skipped_count"],
            "persisted": persisted,
            "games": tuple(
                self.library.get_games()
            ),
        }


    def _require_library(self):
        if not getattr(self, "library_enabled", True):
            raise ValueError("RVDB unavailable. Install a validated bundle and restart before scanning.")

    def reload_sources(self):
        self._require_library()
        return self.library.reload_sources()


    def refresh_artwork(
        self,
        directory,
    ):

        return self.library.refresh_artwork(
            directory
        )




    def recent(
        self,
        limit=20,
    ):

        return self.library.recent(
            limit=limit
        )


    def record_played(
        self,
        game,
    ):

        return self.library.record_played(
            game
        )


    def set_favorite(
        self,
        game,
        favorite,
    ):

        return self.library.set_favorite(
            game,
            favorite,
        )

    def collection_names(self):

        return self.library.collection_names()


    def create_collection(
        self,
        name,
    ):

        return self.library.create_collection(
            name
        )


    def rename_collection(
        self,
        current_name,
        new_name,
    ):

        return self.library.rename_collection(
            current_name,
            new_name,
        )


    def delete_collection(
        self,
        name,
    ):

        return self.library.delete_collection(
            name
        )


    def collection_games(
        self,
        name,
    ):

        return self.library.collection_games(
            name
        )


    def add_to_collection(
        self,
        name,
        game,
    ):

        return self.library.add_to_collection(
            name,
            game,
        )


    def remove_from_collection(
        self,
        name,
        game,
    ):

        return self.library.remove_from_collection(
            name,
            game,
        )

    def platform_statistics(self, platform_id):
        return self.library.platform_statistics(platform_id)

    def discovery_request(self, kind, directory=None):
        self._require_library()
        return self.library.discovery_request(kind, directory)

    @staticmethod
    def prepare_discovery(request, control):
        from services.library.discovery import prepare_library
        return prepare_library(request, control)

    def publish_discovery(self, result):
        return self.library.publish_discovery(result, self.import_source_store)
