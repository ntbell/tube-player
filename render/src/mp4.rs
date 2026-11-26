//! Minimal MP4 reader: finds the H.264 video track, builds its sample table, and hands out
//! samples as Annex-B (start-code) bitstream ready for the hardware decoder.

use std::fs::File;
use std::io::{Read, Seek, SeekFrom};

pub struct Sample {
    pub offset: u64,
    pub size: u32,
    /// Presentation time in track timescale units, relative to the earliest frame.
    pub pts: i64,
}

pub struct Track {
    pub width: u32,
    pub height: u32,
    pub timescale: u32,
    nal_len: usize,
    sps: Vec<Vec<u8>>,
    pps: Vec<Vec<u8>>,
    pub samples: Vec<Sample>,
    /// Length of one pass through the clip, in timescale units.
    pub duration: i64,
}

pub struct Reader {
    file: File,
    pub track: Track,
    scratch: Vec<u8>,
}

fn be16(d: &[u8]) -> u32 {
    u16::from_be_bytes([d[0], d[1]]) as u32
}
fn be32(d: &[u8]) -> u32 {
    u32::from_be_bytes([d[0], d[1], d[2], d[3]])
}
fn be64(d: &[u8]) -> u64 {
    u64::from_be_bytes([d[0], d[1], d[2], d[3], d[4], d[5], d[6], d[7]])
}

fn children(mut d: &[u8]) -> Vec<([u8; 4], &[u8])> {
    let mut v = Vec::new();
    while d.len() >= 8 {
        let size = be32(d) as usize;
        let typ = [d[4], d[5], d[6], d[7]];
        let (hdr, size) = match size {
            1 if d.len() >= 16 => (16, be64(&d[8..]) as usize),
            1 => break,
            0 => (8, d.len()),
            s => (8, s),
        };
        if size < hdr || size > d.len() {
            break;
        }
        v.push((typ, &d[hdr..size]));
        d = &d[size..];
    }
    v
}

fn child<'a>(d: &'a [u8], t: &[u8; 4]) -> Option<&'a [u8]> {
    children(d).into_iter().find(|(ty, _)| ty == t).map(|(_, b)| b)
}

fn need<'a>(d: &'a [u8], t: &[u8; 4]) -> Result<&'a [u8], String> {
    child(d, t).ok_or_else(|| format!("MP4 is missing its '{}' box", String::from_utf8_lossy(t)))
}

/// Reads a run of big-endian u32 table entries safely.
fn table(d: &[u8], start: usize, count: usize, stride: usize) -> Result<Vec<&[u8]>, String> {
    if d.len() < start + count * stride {
        return Err("MP4 sample table is truncated".into());
    }
    Ok((0..count).map(|i| &d[start + i * stride..start + (i + 1) * stride]).collect())
}

impl Reader {
    pub fn open(path: &str) -> Result<Reader, String> {
        let mut file = File::open(path).map_err(|e| format!("can't open {path}: {e}"))?;
        let len = file.metadata().map_err(|e| e.to_string())?.len();
        let moov = find_moov(&mut file, len)?;
        let track = parse_moov(&moov)?;
        Ok(Reader { file, track, scratch: Vec::new() })
    }

    /// Writes sample `i` into `out` as Annex-B, with SPS/PPS first when `with_headers`.
    /// Returns the number of bytes written.
    pub fn read_annexb(&mut self, i: usize, with_headers: bool, out: &mut [u8]) -> Result<usize, String> {
        let s = &self.track.samples[i];
        self.scratch.resize(s.size as usize, 0);
        self.file.seek(SeekFrom::Start(s.offset)).map_err(|e| e.to_string())?;
        self.file.read_exact(&mut self.scratch).map_err(|e| format!("reading sample {i}: {e}"))?;
        let mut w = 0;
        let mut put = |nal: &[u8], w: &mut usize| -> Result<(), String> {
            if *w + 4 + nal.len() > out.len() {
                return Err(format!("sample {i} is larger than the decoder's input buffer"));
            }
            out[*w..*w + 4].copy_from_slice(&[0, 0, 0, 1]);
            out[*w + 4..*w + 4 + nal.len()].copy_from_slice(nal);
            *w += 4 + nal.len();
            Ok(())
        };
        if with_headers {
            for p in self.track.sps.iter().chain(self.track.pps.iter()) {
                put(p, &mut w)?;
            }
        }
        let n = self.track.nal_len;
        let mut p = 0;
        while p + n <= self.scratch.len() {
            let len = self.scratch[p..p + n].iter().fold(0usize, |a, &b| (a << 8) | b as usize);
            p += n;
            if p + len > self.scratch.len() {
                return Err(format!("sample {i} has a corrupt NAL length"));
            }
            put(&self.scratch[p..p + len], &mut w)?;
            p += len;
        }
        Ok(w)
    }
}

fn find_moov(f: &mut File, len: u64) -> Result<Vec<u8>, String> {
    let mut pos = 0u64;
    let mut hdr = [0u8; 16];
    while pos + 8 <= len {
        f.seek(SeekFrom::Start(pos)).map_err(|e| e.to_string())?;
        f.read_exact(&mut hdr[..8]).map_err(|e| e.to_string())?;
        let mut size = be32(&hdr) as u64;
        let mut h = 8;
        if size == 1 {
            f.read_exact(&mut hdr[8..16]).map_err(|e| e.to_string())?;
            size = be64(&hdr[8..]);
            h = 16;
        } else if size == 0 {
            size = len - pos;
        }
        if size < h {
            break;
        }
        if &hdr[4..8] == b"moov" {
            let mut v = vec![0u8; (size - h) as usize];
            f.read_exact(&mut v).map_err(|e| e.to_string())?;
            return Ok(v);
        }
        pos += size;
    }
    Err("not an MP4 file (no 'moov' box)".into())
}

fn parse_moov(moov: &[u8]) -> Result<Track, String> {
    for (t, trak) in children(moov) {
        if &t != b"trak" {
            continue;
        }
        let mdia = need(trak, b"mdia")?;
        let hdlr = need(mdia, b"hdlr")?;
        if hdlr.len() < 12 || &hdlr[8..12] != b"vide" {
            continue;
        }
        return parse_video(mdia);
    }
    Err("the file has no video track".into())
}

fn parse_video(mdia: &[u8]) -> Result<Track, String> {
    let mdhd = need(mdia, b"mdhd")?;
    let timescale = if mdhd[0] == 1 { be32(&mdhd[20..]) } else { be32(&mdhd[12..]) };
    let stbl = need(need(mdia, b"minf")?, b"stbl")?;

    // Sample description: avc1 entry with size and avcC.
    let stsd = need(stbl, b"stsd")?;
    if stsd.len() < 16 {
        return Err("MP4 'stsd' box is truncated".into());
    }
    let entry_size = be32(&stsd[8..]) as usize;
    let codec = &stsd[12..16];
    if codec != b"avc1" {
        return Err(format!(
            "video codec is '{}', not H.264 (avc1); convert the clip first",
            String::from_utf8_lossy(codec)
        ));
    }
    let entry = stsd.get(16..8 + entry_size).ok_or("MP4 'avc1' entry is truncated")?;
    let width = be16(&entry[24..]);
    let height = be16(&entry[26..]);
    let avcc = need(&entry[78..], b"avcC")?;
    let nal_len = (avcc[4] & 3) as usize + 1;
    let mut p = 6;
    let mut sps = Vec::new();
    for _ in 0..(avcc[5] & 0x1f) {
        let l = be16(&avcc[p..]) as usize;
        sps.push(avcc[p + 2..p + 2 + l].to_vec());
        p += 2 + l;
    }
    let mut pps = Vec::new();
    let npps = avcc[p];
    p += 1;
    for _ in 0..npps {
        let l = be16(&avcc[p..]) as usize;
        pps.push(avcc[p + 2..p + 2 + l].to_vec());
        p += 2 + l;
    }

    // Sizes.
    let stsz = need(stbl, b"stsz")?;
    let fixed = be32(&stsz[4..]);
    let count = be32(&stsz[8..]) as usize;
    let sizes: Vec<u32> = if fixed != 0 {
        vec![fixed; count]
    } else {
        table(stsz, 12, count, 4)?.into_iter().map(be32).collect()
    };

    // Chunk offsets and sample-to-chunk map -> per-sample file offsets.
    let chunk_offsets: Vec<u64> = if let Some(stco) = child(stbl, b"stco") {
        table(stco, 8, be32(&stco[4..]) as usize, 4)?.into_iter().map(|e| be32(e) as u64).collect()
    } else {
        let co64 = need(stbl, b"co64")?;
        table(co64, 8, be32(&co64[4..]) as usize, 8)?.into_iter().map(be64).collect()
    };
    let stsc = need(stbl, b"stsc")?;
    let stsc: Vec<(u32, u32)> =
        table(stsc, 8, be32(&stsc[4..]) as usize, 12)?.into_iter().map(|e| (be32(e), be32(&e[4..]))).collect();
    let mut offsets = Vec::with_capacity(count);
    for (ci, &base) in chunk_offsets.iter().enumerate() {
        let chunk = ci as u32 + 1;
        let per = stsc.iter().rev().find(|(first, _)| *first <= chunk).map_or(0, |e| e.1);
        let mut off = base;
        for _ in 0..per {
            if offsets.len() == count {
                break;
            }
            offsets.push(off);
            off += sizes[offsets.len() - 1] as u64;
        }
    }
    if offsets.len() != count {
        return Err("MP4 chunk table doesn't match its sample count".into());
    }

    // Decode times, then presentation times via composition offsets.
    let stts = need(stbl, b"stts")?;
    let mut dts = Vec::with_capacity(count);
    let mut t = 0i64;
    for e in table(stts, 8, be32(&stts[4..]) as usize, 8)? {
        for _ in 0..be32(e) {
            dts.push(t);
            t += be32(&e[4..]) as i64;
        }
    }
    dts.resize(count, t);
    let duration = t;
    let mut pts = dts;
    if let Some(ctts) = child(stbl, b"ctts") {
        let mut i = 0;
        for e in table(ctts, 8, be32(&ctts[4..]) as usize, 8)? {
            for _ in 0..be32(e) {
                if i < count {
                    pts[i] += be32(&e[4..]) as i32 as i64;
                    i += 1;
                }
            }
        }
    }
    let first = pts.iter().copied().min().unwrap_or(0);
    let samples = (0..count)
        .map(|i| Sample { offset: offsets[i], size: sizes[i], pts: pts[i] - first })
        .collect();

    Ok(Track { width, height, timescale, nal_len, sps, pps, samples, duration })
}
