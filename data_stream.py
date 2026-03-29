import serial
import time
import csv
import datetime
import os
# Configure the serial connection
# Replace 'COM3' with the port your Arduino is connected to
# Ensure the baud rate (9600) matches the Arduino sketch
arduino = serial.Serial(port='/dev/ttyACM0', baudrate=115200, timeout=1) 

time.sleep(2) # Give the connection a second to settle

base_filename = "data"
extension = ".csv"
storage_dir = "data"

# 1. Determine the correct filename
if not os.path.exists(f"{storage_dir}/{base_filename}{extension}"):
    filename_path = f"{storage_dir}/{base_filename}{extension}"
else:
    count = 1
    # Loop until we find a filename that doesn't exist (e.g., data1.csv, data2.csv)
    while os.path.exists(f"{storage_dir}/{base_filename}{count}{extension}"):
        count += 1
    filename_path = f"{storage_dir}/{base_filename}{count}{extension}"

def read_from_arduino():
    with open(filename_path, 'w', newline='') as file:
        writer = csv.writer(file)
        writer.writerow(['Time', 'min','max','emg_read'])
        while True:
            try:
                # Read a line of data from the serial port, decode it, and strip whitespace
                data = arduino.readline().decode('utf-8').strip()
                if data:
                    data_list = data.split(',')
                    sensor_val = data_list[2]
                    # timestamp = time.strftime('%Y-%m-%d %H:%M:%S')
                    now = datetime.datetime.now()
                    # Format to include ms: YYYY-MM-DD HH:MM:SS:mmm
                    timestamp = now.strftime('%Y-%m-%d %H:%M:%S:%f')[:-3]
                    print(f"{timestamp}: {data_list[0]},{data_list[1]},{sensor_val}")
                    writer.writerow([timestamp, data_list[0], data_list[1], sensor_val])
                else:
                    print('no data!')
            except KeyboardInterrupt:
                print("Serial communication stopped by user")
                break
            except Exception as e:
                print(f"An error occurred: {e}")

if __name__ == "__main__":
    read_from_arduino()
    arduino.close() # Close the serial connection when done
