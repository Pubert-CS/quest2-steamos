/* q3nbd: SteamOS's disk over the USB cable. Waits for tools/q3s_serve.py on the PC and makes /dev/nbd0 from its
 * connection. The PC connects to the headset, so nothing has to be opened in the PC's firewall.
 * The port after it gives the PC the kernel log, from the start and as it grows (SteamOS's services log there too).
 *
 * q3nbd <network interface> <port> <minutes>
 * q3nbd bootloader     restarts the headset into its boot menu; busybox can't
 *
 * Exits with 0 once the disk is there; a process stays behind that passes the kernel's requests to the PC. When the connection
 * ends (the cable was moved, the PC's USB port had a hiccup) it waits for the PC to come back and sends again what was not
 * answered; SteamOS only stands still meanwhile. It restarts the headset (into Quest OS, nothing is flashed) when a request
 * stays unanswered for 90 s, or after <minutes>. It keeps working after switch_root: it is static and needs no file.
 *
 * Built with -DSELFTEST nothing of the headset is touched: the test is the kernel, and both connect to
 * abstract Unix sockets (q3nbd<port>, the kernel's is two after the disk's). */
#include <arpa/inet.h>
#include <endian.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/nbd.h>
#include <net/if.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <sys/reboot.h>
#include <sys/socket.h>
#include <sys/syscall.h>
#include <sys/time.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#define BLOCK 4096
#define SLOTS 16
#define LARGEST (2560 * 512)	/* the kernel's largest request, BLK_DEF_MAX_SECTORS */
#ifndef PR_SET_IO_FLUSHER
#define PR_SET_IO_FLUSHER 57
#endif

static void die(const char *what) { perror(what); exit(1); }
#ifdef SELFTEST
static void restart(int sig) { (void)sig; _exit(1); }
#else
static void restart(int sig) { (void)sig; reboot(RB_AUTOBOOT); _exit(1); }
#endif

/* The kernel's requests the PC has not answered yet. */
static struct slot {
	enum { FREE, WAITING, SENT } state;
	unsigned long turn;
	struct nbd_request q;
	char data[LARGEST];	/* of a write */
} slots[SLOTS];
static char answer[LARGEST];
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed = PTHREAD_COND_INITIALIZER;
static int kernel, pc = -1, listener, sending, kmsg = -1;
static uint64_t size;	/* of the disk, as the PC sends it */

#ifdef SELFTEST
static int listen_on(const char *interface, int port)
{
	struct sockaddr_un a = { .sun_family = AF_UNIX };
	int n = snprintf(a.sun_path + 1, sizeof(a.sun_path) - 1, "q3nbd%d", port), l = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);

	(void)interface;
	if (l < 0 || bind(l, (void *)&a, offsetof(struct sockaddr_un, sun_path) + 1 + n) || listen(l, 1)) die("bind");
	return l;
}
#else
/* on the cable only, never Wi-Fi */
static int listen_on(const char *interface, int port)
{
	struct sockaddr_in6 a = { .sin6_family = AF_INET6, .sin6_port = htons(port) };
	int one = 1, l = socket(AF_INET6, SOCK_STREAM | SOCK_CLOEXEC, 0);

	if (l < 0) die("socket");
	if (setsockopt(l, SOL_SOCKET, SO_BINDTODEVICE, interface, strlen(interface) + 1)) die(interface);
	setsockopt(l, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
	if (bind(l, (void *)&a, sizeof(a)) || listen(l, 1)) die("bind");
	return l;
}
#endif

/* notices within seconds that the other end is gone */
static void watch(int s)
{
	int on = 1, idle = 3, every = 1, times = 4, unanswered = 8000;

	setsockopt(s, IPPROTO_TCP, TCP_NODELAY, &on, sizeof(on));
	setsockopt(s, SOL_SOCKET, SO_KEEPALIVE, &on, sizeof(on));
	setsockopt(s, IPPROTO_TCP, TCP_KEEPIDLE, &idle, sizeof(idle));
	setsockopt(s, IPPROTO_TCP, TCP_KEEPINTVL, &every, sizeof(every));
	setsockopt(s, IPPROTO_TCP, TCP_KEEPCNT, &times, sizeof(times));
	setsockopt(s, IPPROTO_TCP, TCP_USER_TIMEOUT, &unanswered, sizeof(unanswered));
}

static int put(int s, const void *data, size_t n)
{
	const char *p = data;

	while (n) {
		ssize_t r = send(s, p, n, MSG_NOSIGNAL);

		if (r < 0 && errno == EINTR) continue;
		if (r <= 0) return 0;
		p += r; n -= r;
	}
	return 1;
}

static int get(int s, void *data, size_t n)
{
	char *p = data;

	while (n) {
		ssize_t r = recv(s, p, n, 0);

		if (r < 0 && errno == EINTR) continue;
		if (r <= 0) return 0;
		p += r; n -= r;
	}
	return 1;
}

/* The next connection that is from our server and has the same disk. */
static int from_pc(void)
{
	struct { char magic[8]; uint64_t size; } hello;
	struct timeval patience = { .tv_sec = 5 }, forever = { 0 };

	for (;;) {
		int s = accept4(listener, NULL, NULL, SOCK_CLOEXEC);

		if (s < 0) { sleep(1); continue; }
		watch(s);
		setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &patience, sizeof(patience));
		if (get(s, &hello, sizeof(hello)) && !memcmp(hello.magic, "Q3SDISK1", 8) && (!size || size == hello.size)) {
			size = hello.size;
			setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &forever, sizeof(forever));
			return s;
		}
		fprintf(stderr, "q3nbd: not our server\n");
		close(s);
	}
}

static struct slot *oldest(int state)
{
	struct slot *found = NULL;

	for (struct slot *s = slots; s < slots + SLOTS; s++)
		if ((int)s->state == state && (!found || s->turn < found->turn)) found = s;
	return found;
}

static int is(const struct nbd_request *q, int kind) { return (ntohl(q->type) & 0xffff) == (uint32_t)kind; }

/* kernel -> slots. The kernel ends the connection when a request took too long. */
static void *take(void *unused)
{
	static unsigned long turns;
	struct nbd_request q;
	struct slot *s;

	(void)unused;
	for (;;) {
		if (!get(kernel, &q, sizeof(q)) || ntohl(q.magic) != NBD_REQUEST_MAGIC || is(&q, NBD_CMD_DISC) ||
		    ((is(&q, NBD_CMD_READ) || is(&q, NBD_CMD_WRITE)) && ntohl(q.len) > LARGEST)) restart(0);
		pthread_mutex_lock(&lock);
		while (!(s = oldest(FREE))) pthread_cond_wait(&changed, &lock);
		pthread_mutex_unlock(&lock);
		s->q = q;
		if (is(&q, NBD_CMD_WRITE) && !get(kernel, s->data, ntohl(q.len))) restart(0);
		pthread_mutex_lock(&lock);
		s->turn = ++turns;
		s->state = WAITING;
		pthread_cond_broadcast(&changed);
		pthread_mutex_unlock(&lock);
	}
}

/* slots -> PC */
static void *pass(void *unused)
{
	(void)unused;
	pthread_mutex_lock(&lock);
	for (;;) {
		struct slot *s = oldest(WAITING);
		int to = pc, ok;

		if (to < 0 || !s) { pthread_cond_wait(&changed, &lock); continue; }
		s->state = SENT;
		sending = 1;
		pthread_mutex_unlock(&lock);
		ok = put(to, &s->q, sizeof(s->q)) && (!is(&s->q, NBD_CMD_WRITE) || put(to, s->data, ntohl(s->q.len)));
		if (!ok) shutdown(to, SHUT_RDWR);	/* wakes answers() */
		pthread_mutex_lock(&lock);
		sending = 0;
		pthread_cond_broadcast(&changed);
	}
}

static void reconnect(void)
{
	time_t since = time(NULL);
	char line[80];
	int s;

	shutdown(pc, SHUT_RDWR);
	pthread_mutex_lock(&lock);
	while (sending) pthread_cond_wait(&changed, &lock);
	close(pc);
	pc = -1;
	pthread_mutex_unlock(&lock);
	s = from_pc();
	pthread_mutex_lock(&lock);
	for (int i = 0; i < SLOTS; i++)
		if (slots[i].state == SENT) slots[i].state = WAITING;
	pc = s;
	pthread_cond_broadcast(&changed);
	pthread_mutex_unlock(&lock);
	write(kmsg, line, snprintf(line, sizeof(line), "q3nbd: the connection to the PC was gone for %ld s\n", (long)(time(NULL) - since)));
}

/* PC -> kernel. An answer is passed on only when it is there completely. */
static void answers(void)
{
	for (;;) {
		struct pollfd p[2] = { { .fd = pc, .events = POLLIN }, { .fd = listener, .events = POLLIN } };
		struct nbd_reply r;
		struct slot *s = NULL;
		uint32_t n = 0;

		if (poll(p, 2, -1) < 0) continue;
		if (!p[1].revents && get(pc, &r, sizeof(r)) && ntohl(r.magic) == NBD_REPLY_MAGIC) {
			pthread_mutex_lock(&lock);
			for (int i = 0; i < SLOTS; i++)
				if (slots[i].state == SENT && !memcmp(slots[i].q.handle, r.handle, sizeof(r.handle))) s = &slots[i];
			pthread_mutex_unlock(&lock);
			if (s && !r.error && is(&s->q, NBD_CMD_READ)) n = ntohl(s->q.len);
		}
		if (!s || !get(pc, answer, n)) { reconnect(); continue; }	/* gone, or the PC has already connected anew */
		pthread_mutex_lock(&lock);
		s->state = FREE;
		pthread_cond_broadcast(&changed);
		pthread_mutex_unlock(&lock);
		if (!put(kernel, &r, sizeof(r)) || !put(kernel, answer, n)) restart(0);
	}
}

#ifndef SELFTEST
static void *attach(void *nbd)
{
	ioctl(*(int *)nbd, NBD_DO_IT);	/* returns when the kernel gives the disk up */
	restart(0);
	return NULL;
}
#endif

#ifndef SELFTEST
static void send_log(int l)
{
	char record[8192];	/* the kernel gives one record per read */
	ssize_t n;

	for (;;) {
		int s = accept4(l, NULL, NULL, SOCK_CLOEXEC);

		if (s < 0 || lseek(kmsg, 0, SEEK_SET) < 0) _exit(1);
		watch(s);
		while ((n = read(kmsg, record, sizeof(record))) > 0 || (n < 0 && errno == EPIPE))	/* EPIPE: some were overwritten */
			if (n > 0 && send(s, record, n, MSG_NOSIGNAL) != n) break;
		close(s);
	}
}
#endif

int main(int argc, char **argv)
{
	int ready[2], minutes;
	char ok = 0;
	pthread_t t;
#ifndef SELFTEST
	int n, log, ends[2];
#endif

	if (argc == 2 && !strcmp(argv[1], "bootloader")) {
		sync();
		syscall(SYS_reboot, 0xfee1dead, 672274793, 0xa1b2c3d4, "bootloader");
		die("reboot");
	}
	if (argc != 4 || (minutes = atoi(argv[3])) < 1) {
		fprintf(stderr, "usage: q3nbd <interface> <port> <minutes>\n");
		return 2;
	}
#ifndef SELFTEST
	log = listen_on(argv[1], atoi(argv[2]) + 1);
#endif
	listener = listen_on(argv[1], atoi(argv[2]));
#ifdef SELFTEST
	if ((kernel = accept4(listen_on(argv[1], atoi(argv[2]) + 2), NULL, NULL, SOCK_CLOEXEC)) < 0) die("accept");
	pc = from_pc();
#else
	pc = from_pc();
	if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, ends)) die("socketpair");
	kernel = ends[1];
	if ((n = open("/dev/nbd0", O_RDWR | O_CLOEXEC)) < 0) die("/dev/nbd0");
	if (ioctl(n, NBD_SET_BLKSIZE, (unsigned long)BLOCK) ||
	    ioctl(n, NBD_SET_SIZE_BLOCKS, (unsigned long)(be64toh(size) / BLOCK)) ||
	    ioctl(n, NBD_SET_FLAGS, (unsigned long)(NBD_FLAG_HAS_FLAGS | NBD_FLAG_SEND_FLUSH)) ||
	    ioctl(n, NBD_SET_TIMEOUT, 90UL) ||	/* ends NBD_DO_IT; a full SSD in the PC was seen to freeze for 56 s */
	    ioctl(n, NBD_SET_SOCK, (unsigned long)ends[0])) die("nbd");

	/* both processes open their own now: after switch_root they have no /dev any more */
	if (fork() == 0) {
		setsid();
		kmsg = open("/dev/kmsg", O_RDONLY | O_CLOEXEC);
		argv[0][0] = '@';	/* see below */
		signal(SIGHUP, SIG_IGN);
		send_log(log);
	}
#endif
	if (pipe(ready)) die("pipe");
	if (fork() == 0) {
		setsid();
		kmsg = open("/dev/kmsg", O_WRONLY | O_CLOEXEC);
		argv[0][0] = '@';	/* systemd leaves processes named like this alone when it shuts down */
		mlockall(MCL_CURRENT | MCL_FUTURE);
		prctl(PR_SET_IO_FLUSHER, 1, 0, 0, 0);	/* never waits for memory that only this disk could free */
		signal(SIGHUP, SIG_IGN);
		signal(SIGALRM, restart);
		alarm(minutes * 60);
		if (pthread_create(&t, NULL, take, NULL) || pthread_create(&t, NULL, pass, NULL)) _exit(1);
#ifndef SELFTEST
		if (pthread_create(&t, NULL, attach, &n)) _exit(1);
#endif
		write(ready[1], "1", 1);
		close(ready[0]); close(ready[1]);
		answers();
	}
	close(ready[1]);
	return read(ready[0], &ok, 1) == 1 ? 0 : 1;
}
