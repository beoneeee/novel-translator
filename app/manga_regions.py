"""Căn khung chữ theo lòng bóng thoại thật, chỉ bằng Pillow, không gọi AI.

Khung OCR thường lệch: hoặc ôm sát chữ gốc (chữ Việt dài hơn bị nhỏ/tràn), hoặc lấn ra nền tranh
(lớp phủ trắng tràn khỏi bóng). Cách làm: loang (flood fill) từ các điểm nền trong khung chữ, trong một
cửa sổ quanh khung, trên ảnh thu nhỏ đã làm dày nét viền. Vùng được nhận khi khép kín, đặc và không quá
lớn so với khung chữ; bóng dính nhau được chia theo khung chữ gần nhất, hoặc tách thùy bằng phép mở hình
thái khi OCR bỏ sót chữ bóng bên kia. Kết quả: khung bao của lòng bóng và đa giác hình bóng (`shape`).
Không chắc chắn thì giữ nguyên khung cũ.
"""
from collections import deque

from PIL import Image, ImageFilter

FIT_KINDS = ('speech', 'thought', 'narration')
WORK_SIDE = 280          # cạnh dài tối đa của cửa sổ khi loang (px)
TOLERANCE = 52           # sai khác màu tối đa so với màu nền bóng thoại (0–255, theo kênh)
MAX_GROWTH = 9.0         # vùng tìm được tối đa gấp 9 lần diện tích khung chữ (≈ 3 × 3 chiều)
LOBE_RADII = (.02, .05, .09, .14, .2, .27, .34)   # bán kính mòn khi tách thùy, theo cạnh ngắn của vùng
SHAPE_POINTS = 32        # số đỉnh đa giác mô tả lòng bóng
MIN_SOLIDITY = .6        # phần lấp đầy (kể cả nét chữ) / khung bao; elip đặc ≈ .785


def _hex(color):
    color = color.lstrip('#')
    return tuple(int(color[i:i + 2], 16) for i in (0, 2, 4))


def bubble_region(image, box, bg='#ffffff', others=()):
    """Trả (khung [x,y,w,h] thang 0–1000 của lòng bóng thoại chứa `box`, đa giác hình bóng), hoặc None nếu không chắc chắn.

    `others`: khung chữ của các khung khác cùng trang. Hai bóng thoại dính nhau tạo một vùng chung;
    mỗi điểm của vùng thuộc về khung chữ gần nó nhất, nên mỗi khung chỉ lấy phần bóng của mình."""
    W, H = image.size
    x, y, w, h = box
    x0, y0 = x * W / 1000, y * H / 1000
    x1, y1 = (x + w) * W / 1000, (y + h) * H / 1000
    bw, bh = x1 - x0, y1 - y0
    if bw < 4 or bh < 4:
        return None
    # Cửa sổ: bóng thoại hiếm khi lớn hơn ~3 lần khung chữ theo mỗi chiều.
    pad = max(bw, bh) * 1.1 + 0.01 * max(W, H)
    wx0, wy0 = max(0, int(x0 - pad)), max(0, int(y0 - pad))
    wx1, wy1 = min(W, int(x1 + pad) + 1), min(H, int(y1 + pad) + 1)
    crop = image.crop((wx0, wy0, wx1, wy1)).convert('RGB')
    scale = min(1.0, WORK_SIDE / max(crop.size))
    cw, ch = max(1, round(crop.width * scale)), max(1, round(crop.height * scale))
    if scale < 1:
        crop = crop.resize((cw, ch), Image.Resampling.BOX)
    # Làm dày nét tối (viền bóng, nét chữ) để khe hở mảnh trên viền không làm vùng loang tràn ra ngoài.
    crop = crop.filter(ImageFilter.MinFilter(3))
    r0, g0, b0 = _hex(bg)
    data = crop.tobytes()
    n = cw * ch
    ok = bytearray(n)
    for i in range(n):
        j = i * 3
        if abs(data[j] - r0) <= TOLERANCE and abs(data[j + 1] - g0) <= TOLERANCE and abs(data[j + 2] - b0) <= TOLERANCE:
            ok[i] = 1
    # Hạt giống: điểm nền trong 60% giữa khung chữ.
    sx0, sy0 = (x0 - wx0) * scale, (y0 - wy0) * scale
    sx1, sy1 = (x1 - wx0) * scale, (y1 - wy0) * scale
    mx, my = (sx1 - sx0) * .2, (sy1 - sy0) * .2
    ax0, ay0 = max(0, int(sx0 + mx)), max(0, int(sy0 + my))
    ax1, ay1 = min(cw, max(ax0 + 1, int(sx1 - mx))), min(ch, max(ay0 + 1, int(sy1 - my)))
    # Khung chữ không có nét mực nào (OCR ảo, ảnh trắng): không có gì để căn, và vùng loang sẽ phủ kín
    # cửa sổ khiến bước tách thùy chạy đủ mọi bán kính rất lâu.
    bx0, by0 = max(0, int(sx0)), max(0, int(sy0))
    bx1, by1 = min(cw, int(sx1) + 1), min(ch, int(sy1) + 1)
    if all(ok[yy * cw + bx0:yy * cw + bx1].count(0) == 0 for yy in range(by0, by1)):
        return None
    seeds = [yy * cw + xx for yy in range(ay0, ay1) for xx in range(ax0, ax1) if ok[yy * cw + xx]]
    if len(seeds) < max(3, .15 * (ax1 - ax0) * (ay1 - ay0)):
        return None   # chữ nằm trên tranh/nền tối, không phải lòng bóng thoại
    seen = bytearray(n)
    queue = deque(seeds)
    for s in seeds:
        seen[s] = 1
    pixels = []
    while queue:
        i = queue.popleft()
        pixels.append(i)
        xx = i % cw
        if xx > 0 and not seen[i - 1] and ok[i - 1]: seen[i - 1] = 1; queue.append(i - 1)
        if xx < cw - 1 and not seen[i + 1] and ok[i + 1]: seen[i + 1] = 1; queue.append(i + 1)
        if i >= cw and not seen[i - cw] and ok[i - cw]: seen[i - cw] = 1; queue.append(i - cw)
        if i + cw < n and not seen[i + cw] and ok[i + cw]: seen[i + cw] = 1; queue.append(i + cw)
    # Tách bóng dính nhau: điểm nào gần khung chữ khác hơn thì không thuộc bóng này.
    rivals = []
    for ox, oy, ow, oh in others:
        r = ((ox * W / 1000 - wx0) * scale, (oy * H / 1000 - wy0) * scale,
             ((ox + ow) * W / 1000 - wx0) * scale, ((oy + oh) * H / 1000 - wy0) * scale)
        if r[2] > 0 and r[3] > 0 and r[0] < cw and r[1] < ch:
            rivals.append(r)
    if rivals:
        def dist(rect, px, py):
            # Khoảng cách tới tâm khung, chuẩn hóa theo cỡ khung: vẫn chia đúng khi hai khung OCR chồng lên nhau.
            dx = (px - (rect[0] + rect[2]) / 2) / max(1.0, rect[2] - rect[0])
            dy = (py - (rect[1] + rect[3]) / 2) / max(1.0, rect[3] - rect[1])
            return dx * dx + dy * dy
        own = (sx0, sy0, sx1, sy1)
        kept = []
        for i in pixels:
            py, px = divmod(i, cw)
            d = dist(own, px, py)
            if any(dist(r, px, py) < d for r in rivals):
                seen[i] = 0
            else:
                kept.append(i)
        pixels = kept
    if not pixels:
        return None
    frame = (cw, ch, wx0, wy0, wx1, wy1, W, H)
    bounds = _judge(pixels, seen, frame)
    if bounds is None:
        # Vùng rò ra ngoài qua khe hở, hoặc dính với bóng khác (OCR bỏ sót chữ bóng kia): làm mòn để cắt "cổ" hẹp,
        # giữ thùy chứa khung chữ rồi nở lại trong vùng cũ. Thử từ mòn ít tới mòn nhiều.
        xs = [i % cw for i in pixels]; ys = [i // cw for i in pixels]
        size = min(max(xs) - min(xs), max(ys) - min(ys)) + 1
        for radius in sorted({max(2, round(size * f)) for f in LOBE_RADII}):
            lobe = _lobe(seen, [i for i in seeds if seen[i]], cw, ch, radius)
            if not lobe:
                continue
            bounds = _judge(*lobe, frame)
            if bounds:
                pixels, seen = lobe
                break
        if bounds is None:
            return None
    left, top, right, bottom = bounds
    # Bù 1 điểm ảnh do MinFilter làm lòng bóng co lại.
    left, top, right, bottom = left - 1, top - 1, right + 2, bottom + 2
    px0, py0 = wx0 + left / scale, wy0 + top / scale
    px1, py1 = wx0 + right / scale, wy0 + bottom / scale
    if (px1 - px0) * (py1 - py0) > MAX_GROWTH * bw * bh:
        return None
    # Khung chữ OCR không được thò ra ngoài vùng quá nhiều (dấu hiệu khung trùm nhiều bóng).
    if x0 < px0 - .3 * bw or x1 > px1 + .3 * bw or y0 < py0 - .3 * bh or y1 > py1 + .3 * bh:
        return None
    nx0, ny0 = max(0, int(px0 * 1000 / W)), max(0, int(py0 * 1000 / H))
    nx1, ny1 = min(1000, -int(-px1 * 1000 // W)), min(1000, -int(-py1 * 1000 // H))
    if nx1 - nx0 < 2 or ny1 - ny0 < 2:
        return None
    box = [nx0, ny0, nx1 - nx0, ny1 - ny0]
    return box, _outline(pixels, seen, cw, (left, top, right, bottom), box, (wx0, wy0, scale, W, H))


def _judge(pixels, seen, frame):
    """Khung bao (trái, trên, phải, dưới) nếu vùng là một lòng bóng khép kín, đặc; None nếu không."""
    cw, ch, wx0, wy0, wx1, wy1, W, H = frame
    left, top, right, bottom = cw, ch, -1, -1
    for i in pixels:
        yy, xx = divmod(i, cw)
        if xx < left: left = xx
        if xx > right: right = xx
        if yy < top: top = yy
        if yy > bottom: bottom = yy
    # Chạm mép cửa sổ (mà mép đó không phải mép trang) = vùng không khép kín.
    if (left == 0 and wx0 > 0) or (top == 0 and wy0 > 0) or (right == cw - 1 and wx1 < W) or (bottom == ch - 1 and wy1 < H):
        return None
    # Trải từ mép trang này sang mép đối diện: là nền trang/khung tranh, không phải một bóng thoại.
    if (left == 0 and right == cw - 1 and wx0 == 0 and wx1 == W) or (top == 0 and bottom == ch - 1 and wy0 == 0 and wy1 == H):
        return None
    rw, rh = right - left + 1, bottom - top + 1
    # Độ đặc theo khoảng phủ từng hàng (từ điểm trái nhất tới phải nhất của vùng): nét chữ bên trong,
    # kể cả dòng chữ chạm sát viền, được tính là lấp đầy; vệt loang mảnh theo khe hở thì không.
    spans = 0
    for yy in range(top, bottom + 1):
        row = seen[yy * cw + left: yy * cw + right + 1]
        first = row.find(1)
        if first >= 0:
            spans += row.rfind(1) - first + 1
    if spans / (rw * rh) < MIN_SOLIDITY:
        return None
    return left, top, right, bottom


_TO01 = bytes.maketrans(b'\x00\x01', b'01')


def _lobe(seen, seeds, cw, ch, radius):
    """Mở hình thái (mòn `radius` lần rồi nở lại) trên mặt nạ vùng, chỉ giữ thùy nối với hạt giống.
    Mặt nạ là một số nguyên lớn (bit i = điểm i) nên mỗi phép mòn/nở chỉ là vài phép dịch bit."""
    n = cw * ch
    if not seeds:
        return None
    full = (1 << n) - 1
    region = int(bytes(seen).translate(_TO01)[::-1], 2)
    not_first = int((('0' + '1' * (cw - 1)) * ch)[::-1], 2)
    not_last = int((('1' * (cw - 1) + '0') * ch)[::-1], 2)
    def erode(m):
        return m & ((m << 1) & not_first) & ((m >> 1) & not_last) & (m << cw) & (m >> cw) & full
    def dilate(m):
        return (m | ((m << 1) & not_first) | ((m >> 1) & not_last) | (m << cw) | (m >> cw)) & full
    # Lấp "lỗ" (nét chữ) trước: phần ngoài vùng không nối được ra mép cửa sổ là chữ nằm trong bóng.
    # Không lấp thì mỗi lần mòn, lỗ quanh chữ nở to và nuốt luôn các hạt giống.
    outside = full & ~region
    border = int(('1' * cw + ('1' + '0' * (cw - 2) + '1') * (ch - 2) + '1' * cw)[::-1], 2) if ch > 1 and cw > 1 else full
    reach = outside & border
    while True:
        grown = dilate(reach) & outside
        if grown == reach:
            break
        reach = grown
    region = full & ~reach
    core = region
    for _ in range(radius):
        core = erode(core)
    part = 0
    for i in seeds:
        if core >> i & 1:
            part |= 1 << i
    if not part:
        return None
    while True:
        grown = dilate(part) & core
        if grown == part:
            break
        part = grown
    for _ in range(radius + 1):
        part = dilate(part) & region
    if part == region:
        return None   # không cắt được gì: cùng kết quả cũ
    bits = format(part, f'0{n}b')[::-1].encode()
    mask = bytearray(bits.translate(bytes.maketrans(b'01', b'\x00\x01')))
    pixels, start = [], 0
    while True:
        i = bits.find(b'1', start)
        if i < 0:
            break
        pixels.append(i); start = i + 1
    return pixels, mask


def _outline(pixels, seen, cw, bounds, box, frame, rays=SHAPE_POINTS):
    """Đa giác lòng bóng: từ trọng tâm vùng, mỗi tia lấy điểm xa nhất còn thuộc vùng (nét chữ là "lỗ" nên
    không làm tia dừng sớm). Tọa độ 0–1000 theo khung `box`, để lớp phủ và chữ theo đúng hình bóng thật."""
    import math
    left, top, right, bottom = bounds
    wx0, wy0, scale, W, H = frame
    cx = sum(i % cw for i in pixels) / len(pixels)
    cy = sum(i // cw for i in pixels) / len(pixels)
    reach = math.hypot(right - left, bottom - top)
    bx, by = box[0] * W / 1000, box[1] * H / 1000
    bw, bh = max(1e-6, box[2] * W / 1000), max(1e-6, box[3] * H / 1000)
    points = []
    for k in range(rays):
        angle = 2 * math.pi * k / rays
        dx, dy = math.cos(angle), math.sin(angle)
        far, t = 0.0, 0.0
        while t <= reach:
            xx, yy = int(round(cx + dx * t)), int(round(cy + dy * t))
            if left <= xx <= right and top <= yy <= bottom and seen[yy * cw + xx]:
                far = t
            t += .5
        far += 1.2   # bù phần MinFilter làm co lòng bóng
        px, py = wx0 + (cx + dx * far + .5) / scale, wy0 + (cy + dy * far + .5) / scale
        points.append((min(1000, max(0, round((px - bx) / bw * 1000))), min(1000, max(0, round((py - by) / bh * 1000)))))
    # Bao lồi: dòng chữ gốc chạm sát viền làm tia dừng sớm, tạo vết lõm để lộ chữ cũ; bóng thoại hầu như là hình lồi.
    return [list(p) for p in _hull(points)]


def _hull(points):
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts
    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0: lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0: upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def _overlap(a, b):
    x, y, w, h = a
    u, v, s, t = b
    inter = max(0, min(x + w, u + s) - max(x, u)) * max(0, min(y + h, v + t) - max(y, v))
    return inter / max(1, min(w * h, s * t))


def _junk(b):
    """Khung chỉ có dấu câu/số trang: không hiển thị, và khung OCR của nó hay lệch/quá to nên không dùng làm mốc."""
    src = (b.src or '').strip()
    return not b.edited and (not any(c.isalnum() for c in src) or src.isdecimal())


def fit_regions(image, bubbles):
    """Căn các khung chưa sửa tay theo lòng bóng thoại; trả số khung đã căn.
    `text_box` giữ khung chữ OCR gốc (làm mốc cho lần căn sau, cảnh báo lệch); `shape` là hình bóng thật."""
    plan = {}
    for b in bubbles:
        if b.box_edited or b.hidden or b.kind not in FIT_KINDS or _junk(b):
            continue
        seed = b.text_box or b.box
        rivals = [o.text_box or o.box for o in bubbles if o.id != b.id and not o.hidden and o.kind != 'sfx' and not _junk(o)]
        found = bubble_region(image, seed, b.bg, rivals)
        if found:
            plan[b.id] = (seed, *found)
    # Hai khung rơi vào gần như cùng một vùng (OCR tách đôi một bóng) → căn cả hai sẽ chồng chữ: giữ nguyên.
    ids = list(plan)
    clash = set()
    for i, a in enumerate(ids):
        for bid in ids[i + 1:]:
            if _overlap(plan[a][1], plan[bid][1]) > .6:
                clash.update((a, bid))
    others = {b.id: (b.text_box or b.box) for b in bubbles if not b.hidden and not _junk(b)}
    for bid, (seed, region, _) in plan.items():
        # Vùng căn không được trùm lên chữ của khung khác.
        if any(o != bid and _overlap(box, region) > .5 for o, box in others.items()):
            clash.add(bid)
    fitted = 0
    for b in bubbles:
        if b.id in plan and b.id not in clash:
            seed, region, shape = plan[b.id]
            b.text_box, b.box, b.shape = seed, region, shape
            fitted += 1
    return fitted
