"""File and directory operations, including the protected-path guard."""

from __future__ import annotations

from pathlib import Path

import pytest

from client.modules.files import (
    FileOperationError,
    copy_path,
    create_folder,
    delete_path,
    list_directory,
    move_path,
    path_size,
    read_text_file,
    resolve_path,
)


class TestResolvePath:
    def test_expands_user(self):
        assert resolve_path("~", must_exist=True) == Path.home().resolve()

    def test_relative_path_resolves_against_home(self):
        # A bare "Downloads" must mean the one in the user's home directory,
        # not a folder under wherever the agent process happens to run.
        resolved = resolve_path("some-relative-subdir", must_exist=False)
        assert resolved == (Path.home() / "some-relative-subdir").resolve()

    def test_missing_path_raises(self, sandbox):
        with pytest.raises(FileOperationError, match="does not exist"):
            resolve_path(str(sandbox / "nope"))

    def test_missing_allowed_when_not_required(self, sandbox):
        assert resolve_path(str(sandbox / "nope"), must_exist=False)

    def test_empty_path_raises(self):
        with pytest.raises(FileOperationError, match="required"):
            resolve_path("")

    def test_whitespace_path_raises(self):
        with pytest.raises(FileOperationError):
            resolve_path("   ")


class TestListDirectory:
    def test_lists_entries(self, sandbox):
        (sandbox / "file.txt").write_text("x")
        (sandbox / "subdir").mkdir()
        result = list_directory(str(sandbox))
        names = [e["name"] for e in result["entries"]]
        assert set(names) == {"file.txt", "subdir"}

    def test_directories_sort_first(self, sandbox):
        (sandbox / "a_file.txt").write_text("x")
        (sandbox / "z_dir").mkdir()
        entries = list_directory(str(sandbox))["entries"]
        assert entries[0]["name"] == "z_dir"
        assert entries[0]["is_dir"]

    def test_hidden_files_excluded_by_default(self, sandbox):
        (sandbox / ".hidden").write_text("x")
        (sandbox / "visible.txt").write_text("x")
        names = [e["name"] for e in list_directory(str(sandbox))["entries"]]
        assert names == ["visible.txt"]

    def test_hidden_files_included_on_request(self, sandbox):
        (sandbox / ".hidden").write_text("x")
        names = [e["name"] for e in list_directory(str(sandbox), show_hidden=True)["entries"]]
        assert ".hidden" in names

    def test_file_target_raises(self, sandbox):
        target = sandbox / "file.txt"
        target.write_text("x")
        with pytest.raises(FileOperationError, match="Not a directory"):
            list_directory(str(target))

    def test_reports_size_and_modified(self, sandbox):
        (sandbox / "f.txt").write_text("12345")
        entry = list_directory(str(sandbox))["entries"][0]
        assert entry["size"] == 5
        assert entry["modified"]


class TestCreateFolder:
    def test_creates_nested(self, sandbox):
        result = create_folder(str(sandbox / "a" / "b" / "c"))
        assert Path(result["resolved_path"]).is_dir()

    def test_existing_path_raises(self, sandbox):
        (sandbox / "exists").mkdir()
        with pytest.raises(FileOperationError, match="already exists"):
            create_folder(str(sandbox / "exists"))

    def test_without_parents_raises(self, sandbox):
        with pytest.raises(FileOperationError, match="parent directory"):
            create_folder(str(sandbox / "x" / "y"), parents=False)


class TestReadTextFile:
    def test_reads_content(self, sandbox):
        target = sandbox / "f.txt"
        target.write_text("line1\nline2\nline3\n")
        result = read_text_file(str(target))
        assert result["content"] == "line1\nline2\nline3"
        assert result["line_count"] == 3
        assert not result["truncated"]

    def test_truncates_and_reports_it(self, sandbox):
        target = sandbox / "f.txt"
        target.write_text("\n".join(f"line{i}" for i in range(100)))
        result = read_text_file(str(target), max_lines=10)
        assert result["line_count"] == 10
        assert result["truncated"]

    def test_exact_line_count_is_not_truncated(self, sandbox):
        target = sandbox / "f.txt"
        target.write_text("a\nb\nc\n")
        assert not read_text_file(str(target), max_lines=3)["truncated"]

    def test_binary_file_is_refused(self, sandbox):
        target = sandbox / "bin.dat"
        target.write_bytes(b"\x00\x01\x02binary")
        with pytest.raises(FileOperationError, match="binary"):
            read_text_file(str(target))

    def test_directory_is_refused(self, sandbox):
        with pytest.raises(FileOperationError, match="is a directory"):
            read_text_file(str(sandbox))

    def test_oversized_file_is_refused(self, sandbox):
        target = sandbox / "big.txt"
        target.write_bytes(b"a" * (3 * 1024 * 1024))
        with pytest.raises(FileOperationError, match="limit"):
            read_text_file(str(target))

    def test_invalid_utf8_is_replaced_not_fatal(self, sandbox):
        target = sandbox / "f.txt"
        target.write_bytes(b"valid \xff\xfe text")
        assert "valid" in read_text_file(str(target))["content"]


class TestCopyAndMove:
    def test_copy_file(self, sandbox):
        source = sandbox / "a.txt"
        source.write_text("data")
        result = copy_path(str(source), str(sandbox / "b.txt"))
        assert Path(result["destination"]).read_text() == "data"
        assert source.exists()

    def test_copy_into_directory_keeps_name(self, sandbox):
        source = sandbox / "a.txt"
        source.write_text("data")
        (sandbox / "target").mkdir()
        result = copy_path(str(source), str(sandbox / "target"))
        assert Path(result["destination"]).name == "a.txt"

    def test_copy_directory_tree(self, sandbox):
        (sandbox / "src" / "nested").mkdir(parents=True)
        (sandbox / "src" / "nested" / "f.txt").write_text("x")
        result = copy_path(str(sandbox / "src"), str(sandbox / "dst"))
        assert (Path(result["destination"]) / "nested" / "f.txt").exists()

    def test_copy_refuses_existing_destination(self, sandbox):
        (sandbox / "a.txt").write_text("1")
        (sandbox / "b.txt").write_text("2")
        with pytest.raises(FileOperationError, match="already exists"):
            copy_path(str(sandbox / "a.txt"), str(sandbox / "b.txt"))

    def test_copy_overwrite(self, sandbox):
        (sandbox / "a.txt").write_text("new")
        (sandbox / "b.txt").write_text("old")
        copy_path(str(sandbox / "a.txt"), str(sandbox / "b.txt"), overwrite=True)
        assert (sandbox / "b.txt").read_text() == "new"

    def test_copy_directory_into_itself_is_refused(self, sandbox):
        (sandbox / "src").mkdir()
        with pytest.raises(FileOperationError, match="into itself"):
            copy_path(str(sandbox / "src"), str(sandbox / "src" / "inner"))

    def test_move_file(self, sandbox):
        source = sandbox / "a.txt"
        source.write_text("data")
        result = move_path(str(source), str(sandbox / "b.txt"))
        assert Path(result["destination"]).read_text() == "data"
        assert not source.exists()

    def test_move_creates_parent_directories(self, sandbox):
        source = sandbox / "a.txt"
        source.write_text("data")
        result = move_path(str(source), str(sandbox / "deep" / "nested" / "b.txt"))
        assert Path(result["destination"]).exists()

    def test_move_refuses_existing_destination(self, sandbox):
        (sandbox / "a.txt").write_text("1")
        (sandbox / "b.txt").write_text("2")
        with pytest.raises(FileOperationError, match="already exists"):
            move_path(str(sandbox / "a.txt"), str(sandbox / "b.txt"))

    def test_move_missing_source_raises(self, sandbox):
        with pytest.raises(FileOperationError, match="does not exist"):
            move_path(str(sandbox / "nope.txt"), str(sandbox / "b.txt"))


class TestDelete:
    def test_delete_file(self, sandbox):
        target = sandbox / "f.txt"
        target.write_text("x")
        assert delete_path(str(target))["removed_count"] == 1
        assert not target.exists()

    def test_delete_empty_directory(self, sandbox):
        target = sandbox / "empty"
        target.mkdir()
        delete_path(str(target))
        assert not target.exists()

    def test_nonempty_directory_needs_recursive(self, sandbox):
        target = sandbox / "full"
        target.mkdir()
        (target / "f.txt").write_text("x")
        with pytest.raises(FileOperationError, match="not empty"):
            delete_path(str(target))
        assert target.exists()

    def test_recursive_delete(self, sandbox):
        target = sandbox / "full"
        (target / "nested").mkdir(parents=True)
        (target / "nested" / "f.txt").write_text("x")
        result = delete_path(str(target), recursive=True)
        assert not target.exists()
        assert result["removed_count"] >= 2

    def test_missing_path_raises(self, sandbox):
        with pytest.raises(FileOperationError, match="does not exist"):
            delete_path(str(sandbox / "nope"))

    def test_filesystem_root_is_protected(self):
        with pytest.raises(FileOperationError, match="root"):
            delete_path(Path(Path.cwd().anchor).as_posix())

    def test_home_directory_is_protected(self):
        with pytest.raises(FileOperationError, match="home directory"):
            delete_path(str(Path.home()))

    @pytest.mark.parametrize(
        "protected",
        [
            "/System",
            "/usr",
            "/etc",
            "/Library",
            "/Applications",
            "/var",
            "/tmp",
            "/bin",
            "/private/etc",
            "/Users",
            "C:\\Windows",
            "C:\\Users",
        ],
    )
    def test_system_paths_are_protected(self, protected):
        if not Path(protected).exists():
            pytest.skip(f"{protected} does not exist on this platform")
        with pytest.raises(FileOperationError, match="protected system path"):
            delete_path(protected)

    def test_symlinked_system_paths_are_protected(self):
        """On macOS /etc is a symlink to /private/etc; both must be refused."""
        for candidate in ("/etc", "/var", "/tmp"):
            if not Path(candidate).exists():
                continue
            with pytest.raises(FileOperationError, match="protected system path"):
                delete_path(candidate)
            resolved = str(Path(candidate).resolve())
            with pytest.raises(FileOperationError, match="protected system path"):
                delete_path(resolved)

    @pytest.mark.parametrize("name", ["Library", "Desktop", "Documents", "Downloads"])
    def test_top_level_home_folders_are_protected(self, name):
        if not (Path.home() / name).exists():
            pytest.skip(f"~/{name} does not exist")
        with pytest.raises(FileOperationError, match="Refusing to delete the whole"):
            delete_path(str(Path.home() / name))


class TestPathSize:
    def test_file_size(self, sandbox):
        target = sandbox / "f.txt"
        target.write_text("12345")
        result = path_size(str(target))
        assert result["size"] == 5
        assert not result["is_dir"]

    def test_directory_size_and_counts(self, sandbox):
        (sandbox / "nested").mkdir()
        (sandbox / "a.txt").write_text("123")
        (sandbox / "nested" / "b.txt").write_text("45")
        result = path_size(str(sandbox))
        assert result["is_dir"]
        assert result["size"] == 5
        assert result["file_count"] == 2
        assert result["dir_count"] == 1

    def test_empty_directory(self, sandbox):
        result = path_size(str(sandbox))
        assert result["size"] == 0
        assert result["file_count"] == 0
