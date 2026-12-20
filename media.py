"""Bounded MP4 container checks for salvaging a fully transferred video.

These checks cannot verify the source, media payload or successful playback.
"""
import os


def is_video(path, size):
    budget = 8192
    with path.open('rb') as f:
        if os.fstat(f.fileno()).st_size != size:
            return False

        def boxes(start, stop):
            nonlocal budget
            while start < stop:
                budget -= 1
                if budget < 0 or stop - start < 8:
                    raise ValueError
                f.seek(start)
                header = f.read(8)
                if len(header) != 8:
                    raise ValueError
                length = int.from_bytes(header[:4], 'big')
                if length == 1:
                    if stop-start < 16:
                        raise ValueError
                    length = int.from_bytes(f.read(8), 'big')
                elif length == 0:
                    length = stop - start
                end = start + length
                if end < f.tell() or end > stop:
                    raise ValueError
                yield header[4:], f.tell(), end
                start = end

        def video_track(start, stop):
            for kind, a, b in boxes(start, stop):
                if kind != b'trak':
                    continue
                for sub, x, y in boxes(a, b):
                    if sub != b'mdia':
                        continue
                    for key, i, j in boxes(x, y):
                        if key == b'hdlr' and j-i >= 24:
                            f.seek(i+8)
                            if f.read(4) == b'vide':
                                return True
            return False

        try:
            top = boxes(0, size)
            kind, a, b = next(top)
            if kind != b'ftyp' or b-a < 8:
                return False
            data = video = False
            for kind, a, b in top:
                if kind == b'mdat' and b > a:
                    data = True
                elif kind == b'moov' and video_track(a, b):
                    video = True
            return data and video
        except (ValueError, StopIteration):
            return False
