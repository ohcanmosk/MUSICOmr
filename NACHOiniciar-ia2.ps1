docker run -it --rm --pull=always `
  -e SANDBOX_USER_ID=0 `
  -e WORKSPACE_MOUNT_PATH="/host_mnt/d/Proyectos/Software-NAcho/MUSIComr" `
  -v "D:\Proyectos\Software-NAcho\MUSIComr:/opt/workspace_base" `
  -v "D:\Proyectos\Software-NAcho\openhands-estado:/.openhands" `
  -v /var/run/docker.sock:/var/run/docker.sock `
  -p 3000:3000 `
  --add-host host.docker.internal:host-gateway `
  --name openhands-app `
  ghcr.io/all-hands-ai/openhands:main