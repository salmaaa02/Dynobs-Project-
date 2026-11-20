# Example IaC scenario for the experiments: create/destroy Proxmox VMs with Terraform while
# dynobs keeps monitoring in sync. Also use `terraform apply` next to hand-made VMs to
# exercise the "IaC-managed + manual" scenarios.
#
# NOT executed in the authoring environment (no Proxmox/Terraform there): `terraform validate`
# runs in CI; verify `apply` against your own cluster.
#
#   cp terraform.tfvars.example terraform.tfvars   # then edit
#   export TF_VAR_pve_api_token='terraform@pve!tf=SECRET'   # created by lab/proxmox-setup.sh
#   terraform init && terraform apply -var vm_count=3
#   # dynobs reads terraform.tfstate (config: [iac] terraform_state) and labels targets
#   # provisioner="terraform"; VMs you create by hand get provisioner="manual".

terraform {
  required_version = ">= 1.5"
  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = ">= 0.66"
    }
  }
}

variable "pve_endpoint" {
  type        = string
  description = "e.g. https://pve.example.org:8006/"
}

variable "pve_api_token" {
  type        = string
  sensitive   = true
  description = "user@realm!tokenid=secret"
}

variable "pve_insecure" {
  type    = bool
  default = true # self-signed lab certificate
}

variable "node_name" {
  type    = string
  default = "pve1"
}

variable "template_vm_id" {
  type        = number
  description = "VMID of a cloud-init template with qemu-guest-agent and node_exporter installed"
}

variable "vm_count" {
  type    = number
  default = 2
}

variable "vm_id_start" {
  type    = number
  default = 300
}

provider "proxmox" {
  endpoint  = var.pve_endpoint
  api_token = var.pve_api_token
  insecure  = var.pve_insecure
}

resource "proxmox_virtual_environment_vm" "web" {
  count     = var.vm_count
  name      = "tf-web-${count.index + 1}"
  node_name = var.node_name
  vm_id     = var.vm_id_start + count.index
  tags      = ["terraform", "web"]

  clone {
    vm_id = var.template_vm_id
  }

  # dynobs resolves the VM's IP through the guest agent.
  agent {
    enabled = true
  }

  cpu {
    cores = 1
  }

  memory {
    dedicated = 1024
  }

  initialization {
    ip_config {
      ipv4 {
        address = "dhcp"
      }
    }
  }
}

output "vm_ids" {
  value = proxmox_virtual_environment_vm.web[*].vm_id
}
