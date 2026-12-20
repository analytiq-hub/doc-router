# DocRouter Community Edition AMI.
#
#   uv run ami build v54.0.0 [--vars <path to ami.pkrvars.hcl>]
#
# Installs the release bundle (docrouter-ami-bundle-<version>.tar.gz) on Ubuntu 24.04 with Docker,
# pre-pulls the images and enables DocRouter without starting it. First boot generates the
# per-instance secrets (deploy/ami/files/firstboot.sh). Account-specific values (subnet, accounts to
# share with) come from a variables file kept outside this repository.

packer {
  required_plugins {
    amazon = {
      source  = "github.com/hashicorp/amazon"
      version = ">= 1.3.0"
    }
  }
}

variable "version" {
  type        = string
  description = "Release tag baked into the AMI, e.g. v54.0.0"
  validation {
    condition     = can(regex("^v[0-9]+\\.[0-9]+\\.[0-9]+(-[0-9A-Za-z.]+)?$", var.version))
    error_message = "The version must be a release tag such as v54.0.0."
  }
}

variable "bundle" {
  type        = string
  description = "Local path of docrouter-ami-bundle-<version>.tar.gz (uv run ami downloads it from the release)"
}

variable "region" {
  type    = string
  default = "us-east-1" # AWS Marketplace ingests AMIs from us-east-1
}

variable "subnet_id" {
  type    = string
  default = null # null: the default VPC
}

variable "ami_users" {
  type    = list(string)
  default = [] # account IDs the AMI is shared with (the test account)
}

variable "instance_type" {
  type    = string
  default = "t3.large"
}

locals {
  name = "docrouter-ce-${var.version}"
}

source "amazon-ebs" "docrouter" {
  region                      = var.region
  subnet_id                   = var.subnet_id
  associate_public_ip_address = true
  instance_type               = var.instance_type
  ssh_username                = "ubuntu"
  temporary_key_pair_type     = "ed25519"
  # The temporary security group allows SSH only from the public IP running Packer.
  temporary_security_group_source_public_ip = true

  ami_name        = "${local.name}-{{timestamp}}"
  ami_description = "DocRouter Community Edition ${var.version}"
  ami_users       = var.ami_users
  imds_support    = "v2.0" # instances launched from the AMI require IMDSv2
  ena_support     = true
  sriov_support   = true

  # The build instance also requires IMDSv2.
  metadata_options {
    http_endpoint               = "enabled"
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }

  source_ami_filter {
    filters = {
      name                = "ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"
      architecture        = "x86_64"
      virtualization-type = "hvm"
      root-device-type    = "ebs"
    }
    owners      = ["099720109477"] # Canonical
    most_recent = true
  }

  launch_block_device_mappings {
    device_name           = "/dev/sda1"
    volume_size           = 30
    volume_type           = "gp3"
    delete_on_termination = true
  }

  tags = {
    Name             = local.name
    DocRouterVersion = var.version
    BaseAMI          = "{{ .SourceAMIName }}"
  }
  snapshot_tags = {
    Name             = local.name
    DocRouterVersion = var.version
  }
  run_tags = {
    Name = "packer-${local.name}"
  }
}

build {
  sources = ["source.amazon-ebs.docrouter"]

  provisioner "file" {
    source      = var.bundle
    destination = "/tmp/docrouter-bundle.tar.gz"
  }

  provisioner "shell" {
    script           = "${path.root}/install.sh"
    environment_vars = ["VERSION=${var.version}"]
    # {{ .Vars }} carries environment_vars; sudo VAR=value passes them through to the script.
    execute_command = "sudo {{ .Vars }} bash '{{ .Path }}'"
  }

  # Readable record of what is in the AMI (images by digest, package versions), next to the build.
  provisioner "file" {
    direction   = "download"
    source      = "/opt/docrouter/IMAGES.lock"
    destination = "${path.root}/dist/IMAGES-${var.version}.lock"
  }

  provisioner "shell" {
    script          = "${path.root}/cleanup.sh"
    execute_command = "sudo bash '{{ .Path }}'"
  }

  post-processor "manifest" {
    output     = "${path.root}/dist/packer-manifest.json"
    strip_path = true
    custom_data = {
      version = var.version
    }
  }
}
