NOVEL TRANSLATOR IMPORTER

Ban 2.3.0 - MangaFire va atsu.moe:
- Trong app, tao/chon bo loai Manga, dan link mot chuong dang doc (khong phai link trang bo).
- MangaFire dung link dang /title/.../chapter/...; link /read/... cu co the chuyen ve trang bo.
- Tien ich tu chon Long strip / doc doc, cuon cho anh lazy-load hien du; thong bao so trang da tai.
- Doc chuong tiep theo nut Chapter Next (MangaFire) hoac danh sach select (atsu), khong doan so tu URL.
- Anh/canvas duoc doc trong Chrome, gui base64; khong xuat cookie, khong de server Python tai thay.
- Neu moi tai duoc N/M trang sau 60 giay hoac canvas bi tainted, kiem tra tab nguon va thu lai; khong luu chuong thieu trang.
- Tai anh tuan tu, khong tai nhieu chuong song song. Chi dung ca nhan.
- MangaDex dung khung Tu MangaDex trong app, khong can tien ich.

1. Mo chrome://extensions tren Chrome may tinh.
2. Bat Developer mode (Che do danh cho nha phat trien).
3. Chon Load unpacked (Tai tien ich da giai nen), chon thu muc chua manifest.json nay.
4. Bam bieu tuong tien ich -> Ket noi. Giu tab ket noi mo.
5. Cho phep truy cap website khi Chrome hoi. Mo Novel Translator HTTPS, chon bo truyen -> Chuong -> Nhap truyen tu link.

Tien ich doc tab truyen do no mo theo link ban chon va gui chuong ve localhost.
Neu trang yeu cau xac minh, ban phai tu xu ly trong tab truyen.
Khong lay API key, cookie, tai khoan, lich su duyet web, hay du lieu cac tab khac.
Quyen localhost de ket noi app; quyen website tuy chon de doc chuong va anh tu nhieu nguon.

Ban 2.1.0:
- Khong con doc nham chuong cu khi tab chua kip chuyen sang chuong moi.
- Doi noi dung tai xong (trang tai bang JavaScript) truoc khi gui, khong lay nua chuong.
- Nhan anh lazy-load (data-src, noscript), bo anh dem/icon/nut ung ho; chuong chi co anh minh hoa van nhap duoc.
- Nhan nut chuong tiep dang icon, tieng Viet/Trung/Nhat/Han; nut tro ve chinh trang hoac muc luc = chuong cuoi.
- Gui them the <title> de tim so chuong khi tieu de chinh chi la ten truyen.
- Tu mo lai tab truyen neu bi dong, danh thuc tab bi Chrome cho ngu; tab ket noi de nen van chay deu.
Ban 2.0.0: nhan dien noi dung, tieu de, chuong tiep tu nhieu website; khong phu thuoc ten URL.
Bo cuc dac biet: dien CSS selector trong tuy chinh cua app, khong can build lai.
Anh duoc thu qua tab truyen, tien ich va server, ke ca khi gap HTTP 403.
Anh chua tai duoc co the giu cho va bo sung khi nhap lai link, giu nguyen ban dich.
Sau khi cap nhat: doi dich xong moi khoi dong lai server, reload tien ich trong chrome://extensions, dong tab ket noi cu roi mo lai.
Neu cai tu ZIP, giai nen ZIP moi de len thu muc tien ich da tai truoc khi reload.
Ma Mozilla Readability va giay phep Apache-2.0 nam trong vendor/.
