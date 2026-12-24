# ajukas.lights

Widget da barra do Omarchy que controla num lugar só a iluminação do teclado e da
lightbar do Avell Storm Go, do mouse Logitech e do teclado Aula F75.

- Clique esquerdo: abre o card com liga/desliga, cor (amostras, tom ou "Cor do tema",
  que acompanha a cor de destaque do tema do Omarchy mesmo quando ele muda),
  brilho, efeito e velocidade.
- Clique do meio: liga ou desliga todas as luzes de uma vez.
- Abas **Tudo** (todas as luzes juntas), **Notebook** (teclado, lightbar e outras
  luzes do Avell), **Mouse** e **Teclado** (Aula F75). Dentro de Notebook dá para escolher Todas, Teclado
  ou Lightbar. A aba só aparece se o grupo tiver algum dispositivo conectado.

Com a tela bloqueada por mais de 15 minutos (opção `lockOffMin` do widget, 0 desliga)
todas as luzes apagam, sem mexer no estado salvo; ao desbloquear voltam como estavam.

O estado fica salvo em `~/.config/ajukas-lights/lights.json` e é reaplicado ao abrir
o shell, ao voltar da suspensão e quando um dispositivo é reconectado.

## Dispositivos

| Dispositivo | Como | Efeitos |
|---|---|---|
| Teclado do Avell (ITE 8291 `048d:ce00` rev 0.02, 4 zonas RGB) | hidraw, protocolo do [tuxedo-drivers](https://gitlab.com/tuxedocomputers/development/packages/tuxedo-drivers) | fixa, respirar, onda, arco-íris |
| Lightbar do Avell (ITE 8233 `048d:7000`; a rev 0.03 tem barra na frente, com os comandos do `7001`, e atrás, com os do `7000`) | hidraw, idem | fixa, respirar, onda |
| Mouse Logitech (testado com G703 LIGHTSPEED) | `solaar` (HID++ RGB effects) | fixa, respirar, ciclo |
| Teclado Aula F75 pelo receptor 2.4G (Compx `3554:fa09`) | hidraw, modo direto tecla a tecla (protocolo do [OpenRGB !3027](https://gitlab.com/CalcProgrammer1/OpenRGB/-/merge_requests/3027)) | fixa, respirar, ciclo |

Ao controlar o mouse, o plugin liga o `rgb_control` do Solaar, que tira a luz do perfil
interno do mouse. Para devolver ao perfil: `solaar config G703 rgb_control false`.

O F75 só aceita cor no modo direto e volta ao efeito próprio 1 a 4 s depois do
último quadro. Por isso o widget mantém rodando `lights-helper.py aula-daemon`, que
reenvia a cor a cada 0,5 s e desenha os efeitos (15 quadros/s). Com o shell
fechado o teclado volta ao efeito salvo nele (o das teclas Fn). Pelo cabo
(`258a:010c`) o protocolo é outro e ainda não é suportado.

## Instalação

```sh
sudo pacman -S solaar
sudo install -m644 ~/project/plugins/ajukas.lights/70-ajukas-lights.rules /etc/udev/rules.d/
sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=hidraw
ln -s ~/project/plugins/ajukas.lights ~/.config/omarchy/plugins/ajukas.lights
omarchy-shell shell rescanPlugins
omarchy plugin enable ajukas.lights
```

A regra udev libera para o usuário logado os dois controladores ITE e o receptor do
Aula, que por padrão só o root acessa (o ajukas.logitech também usa o receptor). Como o plugin é um link simbólico, rode `omarchy restart shell` depois
de alterar o código.

## Arquivos

- `BarWidget.qml`: ícone da barra, estado, fila de gravações e reaplicação.
- `LightsPanel.qml`: conteúdo do card.
- `SliderRow.qml`: componente do card (o mesmo do ajukas.logitech).
- `lights-helper.py`: todo o acesso aos dispositivos, responde em JSON
  (`./lights-helper.py status` para depurar; `set keyboard,lightbar '{...}'` grava
  em vários dispositivos de uma vez).
- `70-ajukas-lights.rules`: regra udev.
