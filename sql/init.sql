-- =====================================================================
-- 新能源汽车充电服务管理系统  数据库建表脚本 + 测试数据
-- 数据库：MySQL 8.0    字符集：utf8mb4
-- 说明：本脚本包含 9 张相互关联的数据表、主键/外键/非空/唯一/默认值/检查约束
-- =====================================================================

CREATE DATABASE IF NOT EXISTS charge_db
    DEFAULT CHARACTER SET utf8mb4
    DEFAULT COLLATE utf8mb4_general_ci;

USE charge_db;

SET FOREIGN_KEY_CHECKS = 0;
DROP TABLE IF EXISTS coupon;
DROP TABLE IF EXISTS maintenance;
DROP TABLE IF EXISTS fault_report;
DROP TABLE IF EXISTS payment;
DROP TABLE IF EXISTS charge_order;
DROP TABLE IF EXISTS vehicle;
DROP TABLE IF EXISTS pile;
DROP TABLE IF EXISTS station;
DROP TABLE IF EXISTS sys_user;
SET FOREIGN_KEY_CHECKS = 1;

-- ---------------------------------------------------------------------
-- 1. sys_user 用户信息表
-- ---------------------------------------------------------------------
CREATE TABLE sys_user (
    user_id      INT AUTO_INCREMENT COMMENT '用户编号（主键）',
    username     VARCHAR(50)  NOT NULL COMMENT '登录名（唯一）',
    password     VARCHAR(128) NOT NULL COMMENT '密码（SHA256 哈希存储）',
    real_name    VARCHAR(20)  NOT NULL COMMENT '真实姓名',
    phone        VARCHAR(11)  NOT NULL COMMENT '手机号码（唯一）',
    role         ENUM('user', 'admin') NOT NULL DEFAULT 'user' COMMENT '角色：普通用户/系统管理员',
    balance      DECIMAL(10,2) NOT NULL DEFAULT 0.00 COMMENT '账户余额（元）',
    create_time  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '注册时间',
    PRIMARY KEY (user_id),
    UNIQUE KEY uk_username (username),
    UNIQUE KEY uk_phone (phone),
    CONSTRAINT ck_phone CHECK (phone REGEXP '^1[3-9][0-9]{9}$'),
    CONSTRAINT ck_balance CHECK (balance >= 0)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT ='用户信息表';

-- ---------------------------------------------------------------------
-- 2. station 充电站表
-- ---------------------------------------------------------------------
CREATE TABLE station (
    station_id   INT AUTO_INCREMENT COMMENT '站点编号（主键）',
    name         VARCHAR(50)  NOT NULL COMMENT '站点名称',
    address      VARCHAR(100) NOT NULL COMMENT '站点详细地址',
    city         VARCHAR(20)  NOT NULL COMMENT '所在城市',
    operator     VARCHAR(30)  COMMENT '运营方',
    open_time    TIME         COMMENT '营业开始时间',
    status       ENUM('营业', '维护') NOT NULL DEFAULT '营业' COMMENT '站点状态',
    create_time  DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '建档时间',
    PRIMARY KEY (station_id)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT ='充电站表';

-- ---------------------------------------------------------------------
-- 3. vehicle 车辆信息表
-- ---------------------------------------------------------------------
CREATE TABLE vehicle (
    vehicle_id       INT AUTO_INCREMENT COMMENT '车辆编号（主键）',
    user_id          INT NOT NULL COMMENT '所属用户（外键）',
    plate_no         VARCHAR(10) NOT NULL COMMENT '车牌号（唯一）',
    brand            VARCHAR(30) NOT NULL COMMENT '品牌',
    model            VARCHAR(30) COMMENT '车型',
    battery_capacity DECIMAL(5,2) COMMENT '电池容量（kWh）',
    create_time      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '绑定时间',
    PRIMARY KEY (vehicle_id),
    UNIQUE KEY uk_plate (plate_no),
    CONSTRAINT fk_vehicle_user FOREIGN KEY (user_id)
        REFERENCES sys_user (user_id) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT ='车辆信息表';

-- ---------------------------------------------------------------------
-- 4. pile 充电桩表
-- ---------------------------------------------------------------------
CREATE TABLE pile (
    pile_id        INT AUTO_INCREMENT COMMENT '充电桩编号（主键）',
    station_id     INT NOT NULL COMMENT '所属站点（外键）',
    pile_no        VARCHAR(20)  NOT NULL COMMENT '桩编号（唯一）',
    pile_type      ENUM('直流快充', '交流慢充') NOT NULL COMMENT '充电类型',
    power_kw       DECIMAL(6,2) NOT NULL COMMENT '额定功率（kW）',
    status         ENUM('空闲', '占用', '故障', '维护') NOT NULL DEFAULT '空闲' COMMENT '桩状态',
    price_per_kwh  DECIMAL(6,2) NOT NULL COMMENT '电价（元/kWh）',
    install_date   DATE COMMENT '投用日期',
    create_time    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '建档时间',
    PRIMARY KEY (pile_id),
    UNIQUE KEY uk_pile_no (pile_no),
    CONSTRAINT fk_pile_station FOREIGN KEY (station_id)
        REFERENCES station (station_id) ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT ck_power CHECK (power_kw > 0),
    CONSTRAINT ck_price CHECK (price_per_kwh > 0)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT ='充电桩表';

-- ---------------------------------------------------------------------
-- 5. charge_order 充电订单表
-- ---------------------------------------------------------------------
CREATE TABLE charge_order (
    order_id     INT AUTO_INCREMENT COMMENT '订单编号（主键）',
    order_no     VARCHAR(30)  NOT NULL COMMENT '订单流水号（唯一）',
    user_id      INT NOT NULL COMMENT '下单用户（外键）',
    pile_id      INT NOT NULL COMMENT '使用充电桩（外键）',
    vehicle_id   INT COMMENT '绑定车辆（外键）',
    start_time   DATETIME NOT NULL COMMENT '充电开始时间',
    end_time     DATETIME COMMENT '充电结束时间',
    duration_min INT NOT NULL DEFAULT 0 COMMENT '充电时长（分钟）',
    energy_kwh   DECIMAL(8,2) NOT NULL DEFAULT 0.00 COMMENT '充电电量（kWh）',
    amount       DECIMAL(10,2) NOT NULL DEFAULT 0.00 COMMENT '订单金额（元）',
    status       ENUM('充电中', '未支付', '已支付', '已退款') NOT NULL DEFAULT '充电中' COMMENT '订单状态',
    create_time  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '下单时间',
    PRIMARY KEY (order_id),
    UNIQUE KEY uk_order_no (order_no),
    CONSTRAINT fk_order_user FOREIGN KEY (user_id)
        REFERENCES sys_user (user_id) ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_order_pile FOREIGN KEY (pile_id)
        REFERENCES pile (pile_id) ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_order_vehicle FOREIGN KEY (vehicle_id)
        REFERENCES vehicle (vehicle_id) ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT ='充电订单表';

-- ---------------------------------------------------------------------
-- 6. payment 支付记录表
-- ---------------------------------------------------------------------
CREATE TABLE payment (
    pay_id      INT AUTO_INCREMENT COMMENT '支付记录编号（主键）',
    order_id    INT NOT NULL COMMENT '关联订单（外键）',
    pay_method  ENUM('微信', '支付宝', '余额') NOT NULL COMMENT '支付方式',
    pay_amount  DECIMAL(10,2) NOT NULL COMMENT '支付金额（元）',
    pay_time    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '支付时间',
    status      ENUM('成功', '退款') NOT NULL DEFAULT '成功' COMMENT '支付状态',
    PRIMARY KEY (pay_id),
    CONSTRAINT fk_payment_order FOREIGN KEY (order_id)
        REFERENCES charge_order (order_id) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT ='支付记录表';

-- ---------------------------------------------------------------------
-- 7. fault_report 故障上报表
-- ---------------------------------------------------------------------
CREATE TABLE fault_report (
    report_id   INT AUTO_INCREMENT COMMENT '上报编号（主键）',
    pile_id     INT NOT NULL COMMENT '故障充电桩（外键）',
    user_id     INT NOT NULL COMMENT '上报用户（外键）',
    description VARCHAR(255) NOT NULL COMMENT '故障描述',
    report_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '上报时间',
    status      ENUM('待处理', '已维修') NOT NULL DEFAULT '待处理' COMMENT '处理状态',
    PRIMARY KEY (report_id),
    CONSTRAINT fk_fault_pile FOREIGN KEY (pile_id)
        REFERENCES pile (pile_id) ON DELETE CASCADE ON UPDATE CASCADE,
    CONSTRAINT fk_fault_user FOREIGN KEY (user_id)
        REFERENCES sys_user (user_id) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT ='故障上报表';

-- ---------------------------------------------------------------------
-- 8. maintenance 维修记录表
-- ---------------------------------------------------------------------
CREATE TABLE maintenance (
    maint_id    INT AUTO_INCREMENT COMMENT '维修记录编号（主键）',
    report_id   INT NOT NULL COMMENT '关联故障上报（外键）',
    worker_name VARCHAR(20)  NOT NULL COMMENT '维修人员',
    fix_content VARCHAR(255) NOT NULL COMMENT '维修内容',
    cost        DECIMAL(10,2) NOT NULL DEFAULT 0.00 COMMENT '维修费用（元）',
    finish_time DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '维修完成时间',
    PRIMARY KEY (maint_id),
    CONSTRAINT fk_maint_report FOREIGN KEY (report_id)
        REFERENCES fault_report (report_id) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT ='维修记录表';

-- ---------------------------------------------------------------------
-- 9. coupon 优惠券表
-- ---------------------------------------------------------------------
CREATE TABLE coupon (
    coupon_id   INT AUTO_INCREMENT COMMENT '优惠券编号（主键）',
    user_id     INT NOT NULL COMMENT '所属用户（外键）',
    title       VARCHAR(50)  NOT NULL COMMENT '优惠券名称',
    discount    DECIMAL(6,2) NOT NULL COMMENT '优惠金额（元）',
    threshold   DECIMAL(6,2) NOT NULL DEFAULT 0.00 COMMENT '使用门槛（元）',
    status      ENUM('未使用', '已使用', '已过期') NOT NULL DEFAULT '未使用' COMMENT '使用状态',
    expire_time DATE NOT NULL COMMENT '过期日期',
    PRIMARY KEY (coupon_id),
    CONSTRAINT fk_coupon_user FOREIGN KEY (user_id)
        REFERENCES sys_user (user_id) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COMMENT ='优惠券表';

-- =====================================================================
-- 测试数据
-- =====================================================================

-- 用户（密码为 SHA256 哈希：admin123 / user1234 / 123456 / test1234）
INSERT INTO sys_user (username, password, real_name, phone, role, balance) VALUES
('admin',  '240be518fabd2724ddb6f04eeb1da5967448d7e831c08c8fa822809f74c720a9', '系统管理员', '13800000000', 'admin', 0.00),
('zhangwei','831c237928e6212bedaa4451a514ace3174562f6761f6a157a2fe5082b36e2fb', '张伟', '13811112222', 'user', 200.00),
('lina',   '8d969eef6ecad3c29a3a629280e686cf0c3f5d5a86aff3ca12020c923adc6c92', '李娜', '13833334444', 'user', 150.50),
('wangfang','937e8d5fbb48bd4949536cd65b8d35c426b80d2f830c5c308e2cdec422ae2244', '王芳', '13855556666', 'user', 88.00);

-- 充电站
INSERT INTO station (name, address, city, operator, open_time, status) VALUES
('平原路快充站',   '红旗区平原路与劳动街交叉口',       '新乡', '国网电动', '08:00:00', '营业'),
('人民公园充电站', '红旗区人民公园南门停车场',         '新乡', '云快充',   '00:00:00', '营业'),
('金穗大道商务区站', '红旗区金穗大道与新飞大道交叉口商务楼停车场', '新乡', '特来电', '00:00:00', '营业'),
('新飞大道慢充站', '红旗区新飞大道新乡医学院附近',     '新乡', '国网电动', '07:30:00', '维护');

-- 车辆
INSERT INTO vehicle (user_id, plate_no, brand, model, battery_capacity) VALUES
(2, '豫A12345', '比亚迪', '秦PLUS EV', 48.00),
(3, '豫B67890', '特斯拉', 'Model 3', 60.00),
(4, '豫C24680', '五菱', '缤果', 31.90);

-- 充电桩
INSERT INTO pile (station_id, pile_no, pile_type, power_kw, status, price_per_kwh, install_date) VALUES
(1, 'A01', '直流快充', 120.00, '空闲', 1.20, '2024-03-12'),
(1, 'A02', '直流快充', 120.00, '占用', 1.20, '2024-03-12'),
(1, 'A03', '直流快充',  60.00, '故障', 1.00, '2024-05-20'),
(2, 'B01', '交流慢充',   7.00, '空闲', 0.80, '2024-06-01'),
(2, 'B02', '交流慢充',   7.00, '空闲', 0.80, '2024-06-01'),
(2, 'B03', '直流快充',  90.00, '故障', 1.10, '2024-07-15'),
(3, 'C01', '直流快充', 120.00, '空闲', 1.25, '2024-02-10'),
(3, 'C02', '直流快充', 120.00, '维护', 1.25, '2024-02-10'),
(3, 'C03', '直流快充',  60.00, '空闲', 1.05, '2024-09-01'),
(4, 'D01', '交流慢充',   7.00, '空闲', 0.75, '2024-08-08'),
(4, 'D02', '交流慢充',   7.00, '占用', 0.75, '2024-08-08'),
(1, 'A04', '交流慢充',   7.00, '空闲', 0.85, '2024-10-10');

-- 充电订单
INSERT INTO charge_order (order_no, user_id, pile_id, vehicle_id, start_time, end_time, duration_min, energy_kwh, amount, status) VALUES
('NO20261201001', 2, 1, 1, '2026-12-01 09:10', '2026-12-01 09:55', 45, 32.50, 39.00, '已支付'),
('NO20261201002', 3, 5, 2, '2026-12-01 10:05', '2026-12-01 11:20', 75, 21.30, 17.04, '已支付'),
('NO20261202003', 2, 2, 1, '2026-12-02 14:30', NULL, 0, 0.00, 0.00, '充电中'),
('NO20261202004', 4, 10, 3, '2026-12-02 16:00', '2026-12-02 17:40', 100, 28.60, 21.45, '已支付'),
('NO20261203005', 3, 6, 2, '2026-12-03 08:20', '2026-12-03 09:05', 45, 35.20, 38.72, '已支付'),
('NO20261203006', 2, 7, 1, '2026-12-03 19:15', '2026-12-03 19:39', 24, 48.00, 60.00, '未支付'),
('NO20261204007', 4, 4, 3, '2026-12-04 09:00', '2026-12-04 10:10', 70, 18.90, 15.12, '已退款'),
('NO20261205008', 3, 9, 2, '2026-12-05 13:40', '2026-12-05 14:25', 45, 30.10, 31.61, '已支付'),
('NO20261206009', 2, 12, 1, '2026-12-06 18:00', '2026-12-06 18:50', 50, 15.40, 13.09, '已支付'),
('NO20261207010', 4, 11, 3, '2026-12-07 10:20', NULL, 0, 0.00, 0.00, '充电中');

-- 支付记录
INSERT INTO payment (order_id, pay_method, pay_amount, pay_time, status) VALUES
(1, '余额',   39.00, '2026-12-01 09:55', '成功'),
(2, '微信',   17.04, '2026-12-01 11:20', '成功'),
(4, '支付宝', 21.45, '2026-12-02 17:40', '成功'),
(5, '微信',   38.72, '2026-12-03 09:05', '成功'),
(8, '余额',   31.61, '2026-12-05 14:25', '成功'),
(9, '微信',   13.09, '2026-12-06 18:50', '成功'),
(7, '支付宝', 15.12, '2026-12-04 10:10', '退款');

-- 故障上报
INSERT INTO fault_report (pile_id, user_id, description, report_time, status) VALUES
(3, 2, '充电桩屏幕无响应，枪头无法归位', '2026-12-02 10:12', '待处理'),
(8, 3, '充电中频繁断电，提示通讯故障',   '2026-12-03 09:40', '已维修'),
(6, 4, '读卡器失灵，无法扫码启动',       '2026-12-05 15:22', '待处理'),
(2, 2, '急停按钮指示灯异常',           '2026-12-06 20:05', '已维修');

-- 维修记录
INSERT INTO maintenance (report_id, worker_name, fix_content, cost, finish_time) VALUES
(2, '刘师傅', '更换通讯模块并测试充电流程正常', 180.00, '2026-12-03 18:30'),
(4, '赵师傅', '更换急停按钮指示灯，复位检查正常',  60.00, '2026-12-07 09:15');

-- 优惠券
INSERT INTO coupon (user_id, title, discount, threshold, status, expire_time) VALUES
(2, '满10减2元', 2.00, 10.00,  '未使用', '2026-12-31'),
(3, '满20减5元', 5.00, 20.00,  '已使用', '2026-12-20'),
(4, '新人立减3元', 3.00, 0.00, '未使用', '2026-12-25'),
(2, '快充8折券', 8.00, 30.00, '已过期', '2026-11-30'),
(3, '满15减3元', 3.00, 15.00, '未使用', '2027-01-15');
