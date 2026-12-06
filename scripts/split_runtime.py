"""Partition the installed venv during the image build. No Pod-time unpack step."""
from pathlib import Path


def partition(root, output):
    groups = [output / str(index) for index in range(3)]
    for directory in groups:
        directory.mkdir(parents=True, exist_ok=True)
    files = []
    residual = 0
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file():
            continue
        size = path.stat().st_size
        if size >= 16 * 1024 * 1024:
            files.append((size, path))
        else:
            residual += size
    sizes = [0, 0, 0, residual]
    for size, path in sorted(files, key=lambda item: (-item[0], item[1].relative_to(root).as_posix())):
        index = sizes.index(min(sizes))
        sizes[index] += size
        if index < len(groups):
            target = groups[index] / path.relative_to(root)
            target.parent.mkdir(parents=True, exist_ok=True)
            path.rename(target)
    print("Installed runtime bytes across four layers:", sizes)


if __name__ == "__main__":
    partition(Path("/opt/venv"), Path("/runtime-parts"))
