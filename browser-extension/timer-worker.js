'use strict';
// Bộ đếm giờ chạy trong worker: Chrome hãm setTimeout của tab nền (tối đa 1 lần/phút sau 5 phút ẩn),
// còn timer trong worker thì không, nên tab kết nối để nền vẫn nhập đều.
self.onmessage = event => { setTimeout(() => self.postMessage(event.data.id), event.data.ms); };
