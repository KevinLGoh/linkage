from tests import elf_fixture, place_fixture

# The pinned ISO 20275 and CLDR lists are fetched data; every test reads the small fixture lists instead.
elf_fixture.install()
place_fixture.install()
