# CAN Toolbox

**Phiên bản {version}** · Phát triển bởi **Long Vo Thien** · Giấy phép MIT

Mã nguồn và bản phát hành: [longvo92/can-toolbox](https://github.com/longvo92/can-toolbox)

CAN Toolbox đọc log CAN như một trace rồi biến chúng thành file cho bước tiếp theo: log đã cắt, dữ liệu MATLAB cho model, hoặc report Excel về thay đổi giữa hai baseline DBC.

## Bạn có thể làm gì

- **So sánh file hoặc folder DBC.** Xem message và signal được thêm, xóa, sửa hoặc đổi tên, cùng giá trị OLD và NEW của CAN ID, vị trí bit, hệ số scale và route Tx/Rx của ECU.
- **Tập trung vào ECU cần kiểm tra.** Giới hạn report theo các node đã chọn và ghép cặp các node ECU đã đổi tên.
- **Chia sẻ report Excel.** Tổng số thay đổi, chi tiết message và signal, cùng cảnh báo khi so sánh folder bỏ qua file không đọc được.
- **Đọc và vẽ log.** Mở log BLF, ASC, MF4, PEAK TRC, candump và CSV dạng trace được decode bằng DBC, vẽ signal với hai cursor đo và lưu lại thiết lập thành workspace.
- **Export một lần ra nhiều định dạng.** Cắt theo thời gian, theo cursor hoặc theo bộ lọc trace rồi ghi BLF, ASC, MF4, CSV, MAT frames, MAT signals hoặc Simulink Dataset từ cùng một lát cắt.

Giao diện và report Excel có thể chọn English hoặc Tiếng Việt riêng, với chủ đề sáng hoặc tối.

## Tài liệu, tải về và góp ý

[Tài liệu](https://github.com/longvo92/can-toolbox#documentation) · [Tải bản phát hành](https://github.com/longvo92/can-toolbox/releases) · [Báo lỗi](https://github.com/longvo92/can-toolbox/issues)

Cùng các trang này nằm trong **Trợ giúp → Tài liệu trên GitHub** và **Trợ giúp → Kho GitHub**.
