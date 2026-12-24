resource "yandex_vpc_network" "net" {
  name = var.vm_net
}

resource "yandex_vpc_subnet" "subnet" {
  name           = var.vm_subnet
  zone           = var.yc_zone
  network_id     = yandex_vpc_network.net.id
  v4_cidr_blocks = ["10.10.0.0/24"]
}

resource "yandex_vpc_security_group" "vm_sg" {
  name       = "${var.vm_name}-sg"
  network_id = yandex_vpc_network.net.id

  # SSH только с личного IP
  ingress {
    protocol       = "TCP"
    description    = "ssh"
    port           = 22
    v4_cidr_blocks = ["${var.personal_ip}/32"]
  }

  # RecSys: Event Collector
  ingress {
    protocol       = "TCP"
    description    = "event_collector"
    port           = 5000
    v4_cidr_blocks = ["0.0.0.0/0"]
  }

  # RecSys: Recommendation Service
  ingress {
    protocol       = "TCP"
    description    = "recommendation_service"
    port           = 5001
    v4_cidr_blocks = ["0.0.0.0/0"]
  }

  # MLflow UI
  ingress {
    protocol       = "TCP"
    description    = "mlflow_ui"
    port           = 5002
    v4_cidr_blocks = ["0.0.0.0/0"]
  }

  egress {
    protocol       = "ANY"
    description    = "any"
    from_port      = 0
    to_port        = 65535
    v4_cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "yandex_compute_disk" "boot" {
  name     = "recsys-boot-disk"
  type     = "network-hdd"
  zone     = var.yc_zone
  size     = var.vm_hdd
  image_id = var.vm_image
}

resource "yandex_compute_instance" "vm" {
  name                      = var.vm_name
  platform_id               = "standard-v3"
  zone                      = var.yc_zone
  allow_stopping_for_update = true

  resources {
    cores  = var.vm_cores
    memory = var.vm_ram
  }

  boot_disk {
    disk_id = yandex_compute_disk.boot.id
  }

  network_interface {
    subnet_id         = yandex_vpc_subnet.subnet.id
    nat               = true
    security_group_ids = [yandex_vpc_security_group.vm_sg.id]
  }

  metadata = {
    ssh-keys = "ubuntu:${var.ssh_public_key}"
  }

  scheduling_policy {
    preemptible = false #Прерываемость (Скидка > 50%)
  }

    # --- Копирование файлов на ВМ ---
  provisioner "file" {
    source      = "${path.module}/../docker-compose.yml" 
    destination = "/home/ubuntu/docker-compose.yml"     
  }

  provisioner "file" {
    source      = "${path.module}/../.env"
    destination = "/home/ubuntu/.env"
  }

  provisioner "file" {
    source      = "${path.module}/../setup.sh"
    destination = "/home/ubuntu/setup.sh"
  }

  provisioner "remote-exec" {
    inline = [
      "chmod +x /home/ubuntu/setup.sh",
      "cd /home/ubuntu",
      "./setup.sh"
    ]
  }

  connection {
    type        = "ssh"
    user        = "ubuntu"
    private_key = file("${path.module}/../ssh-key")
    host        = self.network_interface[0].nat_ip_address
  }
}