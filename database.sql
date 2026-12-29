-- HostelHub (MariaDB 10.4+). Re-running this file RESETS the database.
DROP DATABASE IF EXISTS hostelhub;
CREATE DATABASE hostelhub;
USE hostelhub;

CREATE TABLE hostel(hostel_id INT AUTO_INCREMENT PRIMARY KEY, block VARCHAR(30) NOT NULL UNIQUE);
CREATE TABLE student(student_id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(80) NOT NULL,
 email VARCHAR(120) NOT NULL UNIQUE, phone VARCHAR(15) NOT NULL, department VARCHAR(50) NOT NULL,
 semester INT NOT NULL CHECK(semester BETWEEN 1 AND 8), password_hash VARCHAR(255) NOT NULL);
CREATE TABLE admin(admin_id INT AUTO_INCREMENT PRIMARY KEY, email VARCHAR(120) NOT NULL UNIQUE, password_hash VARCHAR(255) NOT NULL);
CREATE TABLE room(room_id INT AUTO_INCREMENT PRIMARY KEY, hostel_id INT NOT NULL, room_no VARCHAR(10) NOT NULL,
 room_type VARCHAR(20) NOT NULL, capacity INT NOT NULL, occupied INT NOT NULL DEFAULT 0, fee DECIMAL(10,2) NOT NULL,
 UNIQUE(hostel_id,room_no), CHECK(occupied BETWEEN 0 AND capacity), FOREIGN KEY(hostel_id) REFERENCES hostel(hostel_id));
CREATE TABLE booking(booking_id INT AUTO_INCREMENT PRIMARY KEY, student_id INT NOT NULL, room_id INT NOT NULL,
 status ENUM('Pending','Approved','Rejected','Vacated') NOT NULL DEFAULT 'Pending', requested_at DATETIME NOT NULL DEFAULT NOW(),
 FOREIGN KEY(student_id) REFERENCES student(student_id), FOREIGN KEY(room_id) REFERENCES room(room_id));
CREATE TABLE machine(machine_id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(30) NOT NULL UNIQUE, hostel_id INT NOT NULL,
 duration_min INT NOT NULL CHECK(duration_min>0), status ENUM('Available','In Use','Maintenance') NOT NULL DEFAULT 'Available',
 FOREIGN KEY(hostel_id) REFERENCES hostel(hostel_id));
CREATE TABLE laundry_queue(queue_id INT AUTO_INCREMENT PRIMARY KEY, student_id INT NOT NULL, machine_id INT NOT NULL,
 join_time DATETIME NOT NULL DEFAULT NOW(), status ENUM('Waiting','Serving','Done','Cancelled') NOT NULL DEFAULT 'Waiting',
 active_student INT AS (IF(status IN('Waiting','Serving'),student_id,NULL)) PERSISTENT UNIQUE,
 INDEX(machine_id,status,join_time), FOREIGN KEY(student_id) REFERENCES student(student_id),
 FOREIGN KEY(machine_id) REFERENCES machine(machine_id));
CREATE TABLE laundry_session(session_id INT AUTO_INCREMENT PRIMARY KEY, queue_id INT NOT NULL UNIQUE,
 machine_id INT NOT NULL, started_at DATETIME NOT NULL DEFAULT NOW(), ended_at DATETIME,
 active_machine INT AS (IF(ended_at IS NULL,machine_id,NULL)) PERSISTENT UNIQUE,
 FOREIGN KEY(queue_id) REFERENCES laundry_queue(queue_id), FOREIGN KEY(machine_id) REFERENCES machine(machine_id));
CREATE TABLE meal(meal_id INT AUTO_INCREMENT PRIMARY KEY, meal_date DATE NOT NULL, meal_type ENUM('Breakfast','Lunch','Snacks','Dinner') NOT NULL,
 menu VARCHAR(200) NOT NULL, serve_time TIME NOT NULL, status ENUM('Preparing','Ready','Unavailable','Served Out') NOT NULL DEFAULT 'Preparing',
 UNIQUE(meal_date,meal_type));
CREATE TABLE mess_queue(token_id INT AUTO_INCREMENT PRIMARY KEY, meal_id INT NOT NULL, student_id INT NOT NULL,
 token_no INT NOT NULL, status ENUM('Waiting','Serving','Completed','Cancelled') NOT NULL DEFAULT 'Waiting',
 UNIQUE(meal_id,token_no), FOREIGN KEY(meal_id) REFERENCES meal(meal_id), FOREIGN KEY(student_id) REFERENCES student(student_id));
CREATE TABLE resource(resource_id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(30) NOT NULL UNIQUE, status VARCHAR(20) NOT NULL,
 updated_at DATETIME NOT NULL DEFAULT NOW() ON UPDATE NOW());
CREATE TABLE complaint(complaint_id INT AUTO_INCREMENT PRIMARY KEY, student_id INT NOT NULL, category VARCHAR(30) NOT NULL,
 details VARCHAR(300) NOT NULL, status ENUM('Pending','In Progress','Resolved') NOT NULL DEFAULT 'Pending',
 created_at DATETIME NOT NULL DEFAULT NOW(), FOREIGN KEY(student_id) REFERENCES student(student_id));
CREATE TABLE notice(notice_id INT AUTO_INCREMENT PRIMARY KEY, title VARCHAR(100) NOT NULL, body VARCHAR(400) NOT NULL, notice_date DATE NOT NULL);

CREATE VIEW v_machine AS SELECT m.*, h.block, COUNT(q.queue_id) waiting FROM machine m JOIN hostel h USING(hostel_id)
 LEFT JOIN laundry_queue q ON q.machine_id=m.machine_id AND q.status='Waiting' GROUP BY m.machine_id;
CREATE VIEW v_queue AS SELECT q.queue_id, q.student_id, s.name student, m.name machine, q.status, q.join_time,
 (SELECT COUNT(*) FROM laundry_queue x WHERE x.machine_id=q.machine_id AND x.status='Waiting'
   AND (x.join_time,x.queue_id)<=(q.join_time,q.queue_id)) position,
 m.duration_min, IFNULL((SELECT GREATEST(0,m.duration_min-TIMESTAMPDIFF(MINUTE,z.started_at,NOW()))
   FROM laundry_session z WHERE z.active_machine=m.machine_id),0) remaining
 FROM laundry_queue q JOIN student s USING(student_id) JOIN machine m USING(machine_id);

DELIMITER //
CREATE TRIGGER trg_session_start AFTER INSERT ON laundry_session FOR EACH ROW
BEGIN
 UPDATE machine SET status='In Use' WHERE machine_id=NEW.machine_id;
 UPDATE laundry_queue SET status='Serving' WHERE queue_id=NEW.queue_id;
END//
CREATE TRIGGER trg_session_end AFTER UPDATE ON laundry_session FOR EACH ROW
BEGIN
 IF OLD.ended_at IS NULL AND NEW.ended_at IS NOT NULL THEN
  UPDATE machine SET status='Available' WHERE machine_id=NEW.machine_id;
  UPDATE laundry_queue SET status='Done' WHERE queue_id=NEW.queue_id;
 END IF;
END//
CREATE PROCEDURE sp_join_queue(IN p_student INT, IN p_machine INT)
BEGIN
 DECLARE v_status VARCHAR(20);
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 SET v_status=(SELECT status FROM machine WHERE machine_id=p_machine FOR UPDATE);
 IF v_status IS NULL OR v_status='Maintenance' THEN
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='This machine cannot be joined right now';
 END IF;
 INSERT INTO laundry_queue(student_id,machine_id) VALUES(p_student,p_machine);
 COMMIT;
END//
-- Ends the current wash (if any) and starts the next waiting student, atomically.
CREATE PROCEDURE sp_next_wash(IN p_machine INT)
BEGIN
 DECLARE v_status VARCHAR(20); DECLARE v_next INT;
 DECLARE EXIT HANDLER FOR SQLEXCEPTION BEGIN ROLLBACK; RESIGNAL; END;
 START TRANSACTION;
 SET v_status=(SELECT status FROM machine WHERE machine_id=p_machine FOR UPDATE);
 UPDATE laundry_session SET ended_at=NOW() WHERE machine_id=p_machine AND ended_at IS NULL;
 IF v_status<>'Maintenance' THEN
  SET v_next=(SELECT queue_id FROM laundry_queue WHERE machine_id=p_machine AND status='Waiting'
              ORDER BY join_time,queue_id LIMIT 1 FOR UPDATE);
  IF v_next IS NOT NULL THEN INSERT INTO laundry_session(queue_id,machine_id) VALUES(v_next,p_machine); END IF;
 END IF;
 COMMIT;
END//
DELIMITER ;

INSERT INTO hostel(block) VALUES('A Block'),('B Block');
INSERT INTO room(hostel_id,room_no,room_type,capacity,fee) VALUES
(1,'101','Single',1,60000),(1,'102','Double',2,45000),(1,'103','Double',2,45000),(1,'104','Triple',3,38000),(1,'105','Four',4,32000),
(2,'201','Single',1,60000),(2,'202','Double',2,45000),(2,'203','Triple',3,38000),(2,'204','Triple',3,38000),(2,'205','Four',4,32000);
INSERT INTO machine(name,hostel_id,duration_min,status) VALUES('Washer A1',1,45,'Available'),('Washer A2',1,45,'Available'),
('Washer A3',1,60,'Maintenance'),('Washer B1',2,45,'Available'),('Washer B2',2,30,'Available'),('Washer B3',2,60,'Maintenance');
INSERT INTO meal(meal_date,meal_type,menu,serve_time,status) VALUES
(CURDATE(),'Breakfast','Idli, vada, sambar','07:30','Served Out'),(CURDATE(),'Lunch','Rice, dal, sabzi, curd','12:30','Ready'),
(CURDATE(),'Snacks','Samosa and tea','16:30','Preparing'),(CURDATE(),'Dinner','Chapati, paneer curry, rice','19:30','Preparing');
INSERT INTO resource(name,status) VALUES('Hot water','Available'),('Water supply','Available'),('Wi-Fi','Available');
INSERT INTO notice(title,body,notice_date) VALUES('Water tank cleaning','Block A, Sunday 10 AM to 12 noon.',CURDATE()),
('Mess timing','Dinner is served from 7:30 PM.',CURDATE());
